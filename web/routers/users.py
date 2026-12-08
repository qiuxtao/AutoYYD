import random

from fastapi import APIRouter, Depends, Form
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.cloud_accounts import CLOUD_ACCOUNT_DUPLICATE, cloud_account_key
from jobs.daily_quota import account_bindings, account_daily_limit, account_key
from web import models
from web.database import get_db
from web.dependencies import check_admin
from web.routers import schools

router = APIRouter()


def _duplicate_account_error(db: Session, account: tuple[str, str]) -> JSONResponse | None:
    bindings = account_bindings(db, account)
    if bindings:
        return JSONResponse({
            "success": False, "message": f"该云运动账号已绑定到「{bindings[0].username}」，请编辑已有账号。",
        })
    return None


def _commit_user(db: Session, account: tuple[str, str]) -> JSONResponse:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if str(exc.orig) != CLOUD_ACCOUNT_DUPLICATE:
            raise
        return _duplicate_account_error(db, account) or JSONResponse({
            "success": False, "message": "该云运动账号已绑定到其他用户。",
        })
    return JSONResponse({"success": True})


@router.post("/users/add")
async def add_user(
    username: str = Form(...),
    yun_username: str = Form(...),
    yun_password: str = Form(...),
    school_id: str = Form(""),
    daily_run_limit: int = Form(0, ge=0, le=9007199254740991),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    account = cloud_account_key(school_id, yun_username)
    school_id, yun_username = account
    if not school_id:
        return JSONResponse({"success": False, "message": "请先选择学校！"})
    if not yun_username:
        return JSONResponse({"success": False, "message": "请填写云运动学号！"})
    duplicate = _duplicate_account_error(db, account)
    if duplicate:
        return duplicate

    existing_user = db.query(models.User).filter(models.User.username == username).first()
    if existing_user:
        return JSONResponse({"success": False, "message": f"系统用户名 '{username}' 已被占用，请更换！"})
    
    school_name = "未知学校"
    school_host = ""
    await schools.load_schools_cache(db)
    for s in schools.GLOBAL_SCHOOLS_CACHE:
        if str(s.get("schoolId", "")) == str(school_id):
            school_name = s.get("schoolName", "")
            school_host = s.get("schoolUrl", "").rstrip("/")
            break

    # 强制校验
    if not await _validate_yun_sync(db, yun_username, yun_password, school_id, school_host):
        return JSONResponse({"success": False, "message": "【强制校验失败】账号或密码错误，或服务器网络异常。"})

    device_id = str(random.randint(1000000000000000, 9999999999999999))
    new_user = models.User(
        username=username,
        yun_username=yun_username,
        yun_password=yun_password,
        school_id=school_id,
        school_host=school_host,
        school_name=school_name,
        daily_run_limit=daily_run_limit,
        device_id=device_id,
        device_name="Xiaomi",
        uuid=device_id,
        sys_edition="14"
    )
    db.add(new_user)
    return _commit_user(db, account)

@router.post("/users/edit")
async def edit_user(
    user_id: int = Form(...),
    username: str = Form(...),
    yun_username: str = Form(...),
    yun_password: str = Form(""),
    school_id: str = Form(""),
    daily_run_limit: int | None = Form(None, ge=0, le=9007199254740991),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if user:
        account = cloud_account_key(school_id, yun_username)
        school_id, yun_username = account
        if not school_id:
            return JSONResponse({"success": False, "message": "请选择学校！"})
        if not yun_username:
            return JSONResponse({"success": False, "message": "请填写云运动学号！"})

        account_changed = account != account_key(user)
        if account_changed:
            duplicate = _duplicate_account_error(db, account)
            if duplicate:
                return duplicate

        if username != user.username:
            existing_user = db.query(models.User).filter(models.User.username == username).first()
            if existing_user:
                return JSONResponse({"success": False, "message": f"系统用户名 '{username}' 已被占用，请更换！"})

        school_name = "未知学校"
        school_host = ""
        await schools.load_schools_cache(db)
        for s in schools.GLOBAL_SCHOOLS_CACHE:
            if str(s.get("schoolId", "")) == str(school_id):
                school_name = s.get("schoolName", "")
                school_host = s.get("schoolUrl", "").rstrip("/")
                break
                
        # 强制校验
        pwd_to_check = yun_password if yun_password else user.yun_password
        if not await _validate_yun_sync(db, yun_username, pwd_to_check, school_id, school_host):
            return JSONResponse({"success": False, "message": "【强制校验失败】账号或密码错误，或服务器网络异常。"})
            
        user.username = username
        user.yun_username = yun_username
        user.school_id = school_id
        user.school_host = school_host
        user.school_name = school_name
        if daily_run_limit is not None:
            user.daily_run_limit = daily_run_limit
        if account_changed:
            user.term_qualified_minutes = None
            user.term_effective_minutes = None
            user.term_runs_updated_at = None
            user.current_term_name = ""
            user.current_qualified_runs = 0
            user.current_effective_runs = None
            user.current_total_runs = 0
            user.term_sync_status = "pending"
            user.term_sync_error = ""
        if yun_password:
            user.yun_password = yun_password
            
        return _commit_user(db, account)
    return JSONResponse({"success": True})

async def _validate_yun_sync(db, yun_username, yun_password, school_id, school_host):
    import time as _time
    config = models.get_or_create_system_config(db)
    if not config:
        return False
        
    from core.version import get_latest_app_version
    app_edition = await get_latest_app_version(db=db)
    md5key = config.yun_md5key
    platform_str = config.yun_platform
    school_login_url = config.yun_school_login_url
    cipherkey = config.yun_cipherkey
    cipherkeyencrypted = config.yun_cipherkey_encrypted
    
    temp_device_id = str(random.randint(1000000000000000, 9999999999999999))
    utc = str(int(_time.time()))
    try:
        from core.auth import AuthManager
        auth = AuthManager(temp_device_id, "Xiaomi", "14", app_edition, md5key, platform_str, cipherkey, cipherkeyencrypted)
        login_res = await auth.login(yun_username, yun_password, school_id, school_host, school_login_url, temp_device_id, utc)
        return bool(login_res and login_res.get("token"))
    except:
        return False

@router.post("/users/validate")
async def validate_user_credentials(
    yun_username: str = Form(...),
    yun_password: str = Form(...),
    school_id: str = Form(""),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    """在添加/编辑用户前，实时验证云运动学号密码是否能正常登录"""
    school_id, yun_username = cloud_account_key(school_id, yun_username)
    if not school_id:
        return JSONResponse({"success": False, "message": "请先选择所属学校"})
    if not yun_username:
        return JSONResponse({"success": False, "message": "请填写云运动学号！"})
    
    school_host = ""
    await schools.load_schools_cache(db)
    for s in schools.GLOBAL_SCHOOLS_CACHE:
        if str(s.get("schoolId", "")) == str(school_id):
            school_host = s.get("schoolUrl", "").rstrip("/")
            break

    is_valid = await _validate_yun_sync(db, yun_username, yun_password, school_id, school_host)
    if is_valid:
        return JSONResponse({"success": True, "message": "登录验证通过"})
    else:
        return JSONResponse({"success": False, "message": "学号或密码错误，验证失败"})


@router.post("/users/delete")
async def delete_user(user_id: int = Form(...), db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if user:
        db.delete(user)
        db.commit()
    return RedirectResponse(url="/", status_code=303)

@router.get("/api/users/{user_id}")
async def get_user_json(user_id: int, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    """给前端编辑弹窗提供用户详情的 JSON 接口"""
    from fastapi.responses import JSONResponse
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        return JSONResponse({"error": "用户不存在"}, status_code=404)
    return JSONResponse({
        "id": user.id,
        "username": user.username,
        "yun_username": user.yun_username,
        "qq_number": user.qq_number or "",
        "qq_notify_type": user.qq_notify_type or "private",
        "school_id": getattr(user, "school_id", ""),
        "daily_run_limit": user.daily_run_limit or 0,
        "effective_daily_run_limit": account_daily_limit(db, account_key(user)),
    })
