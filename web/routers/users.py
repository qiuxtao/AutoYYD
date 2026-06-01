import random

from fastapi import APIRouter, Depends, Form
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from web import models
from web.database import get_db
from web.dependencies import check_admin
from web.routers import schools

router = APIRouter()

@router.post("/users/add")
async def add_user(
    username: str = Form(...),
    yun_username: str = Form(...),
    yun_password: str = Form(...),
    school_id: str = Form(""),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    device_id = str(random.randint(1000000000000000, 9999999999999999))
    uuid_str = device_id
    
    if not school_id:
        from fastapi.responses import JSONResponse
        return JSONResponse({"success": False, "message": "请先选择学校！"})
    
    existing_user = db.query(models.User).filter(models.User.username == username).first()
    if existing_user:
        from fastapi.responses import JSONResponse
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
        from fastapi.responses import JSONResponse
        return JSONResponse({"success": False, "message": "【强制校验失败】账号或密码错误，或服务器网络异常。"})

    new_user = models.User(
        username=username,
        yun_username=yun_username,
        yun_password=yun_password,
        school_id=school_id,
        school_host=school_host,
        school_name=school_name,
        device_id=device_id,
        device_name="Xiaomi",
        uuid=uuid_str,
        sys_edition="14",
        is_active=True
    )
    db.add(new_user)
    db.commit()
    from fastapi.responses import JSONResponse
    return JSONResponse({"success": True})

@router.post("/users/edit")
async def edit_user(
    user_id: int = Form(...),
    username: str = Form(...),
    yun_username: str = Form(...),
    yun_password: str = Form(""),
    school_id: str = Form(""),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if user:
        if not school_id:
            from fastapi.responses import JSONResponse
            return JSONResponse({"success": False, "message": "请选择学校！"})

        if username != user.username:
            existing_user = db.query(models.User).filter(models.User.username == username).first()
            if existing_user:
                from fastapi.responses import JSONResponse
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
            from fastapi.responses import JSONResponse
            return JSONResponse({"success": False, "message": "【强制校验失败】账号或密码错误，或服务器网络异常。"})
            
        user.username = username
        user.yun_username = yun_username
        user.school_id = school_id
        user.school_host = school_host
        user.school_name = school_name
        if yun_password:
            user.yun_password = yun_password
            
        db.commit()
    from fastapi.responses import JSONResponse
    return JSONResponse({"success": True})

@router.post("/api/users/{user_id}/toggle_active")
async def toggle_user_active(
    user_id: int,
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        from fastapi.responses import JSONResponse
        return JSONResponse({"success": False, "message": "User not found"})
    
    user.is_active = not user.is_active
    db.commit()
    from fastapi.responses import JSONResponse
    return JSONResponse({"success": True, "is_active": user.is_active})

async def _validate_yun_sync(db, yun_username, yun_password, school_id, school_host):
    import time as _time
    config = models.get_or_create_system_config(db)
    if not config:
        return False
        
    app_edition = config.yun_app_edition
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
    school_id = Form(""),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    """在添加/编辑用户前，实时验证云运动学号密码是否能正常登录"""
    import time as _time
    from fastapi.responses import JSONResponse
    
    if not school_id:
        return JSONResponse({"success": False, "message": "请先选择所属学校"})
    
    school_name = "未知学校"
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
    })
