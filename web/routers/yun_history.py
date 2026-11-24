from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from core.task_periods import qualified_minute_counts
from web import models
from web.database import get_db
from web.dependencies import check_admin

router = APIRouter()

@router.get("/api/users/{user_id}/terms")
async def get_user_terms_json(user_id: int, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    import time as _time
    import configparser
    from fastapi.responses import JSONResponse
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        return JSONResponse({"success": False, "message": "账户不存在"})
        
    config = models.get_or_create_system_config(db)
    if not config:
        return JSONResponse({"success": False, "message": "系统配置缺失"})

    school_host = getattr(user, "school_host", "")
    school_id = getattr(user, "school_id", "")
    from core.version import get_latest_app_version
    app_edition = await get_latest_app_version(db=db)
    md5key = config.yun_md5key
    platform_str = config.yun_platform
    school_login_url = config.yun_school_login_url
    
    public_key = config.yun_public_key
    private_key = config.yun_private_key
    cipherkey = config.yun_cipherkey
    cipherkeyencrypted = config.yun_cipherkey_encrypted
    
    utc = str(int(_time.time()))
    try:
        from core.auth import AuthManager
        from core.yun import YunCore
        
        auth = AuthManager(user.device_id, user.device_name, user.sys_edition, app_edition, md5key, platform_str, cipherkey, cipherkeyencrypted)
        login_res = await auth.login(user.yun_username, user.yun_password, school_id, school_host, school_login_url, user.uuid, utc)
        
        if not login_res or not login_res.get("token"):
            return JSONResponse({"success": False, "message": "云运动登录获取Token失败"})
            
        token = login_res["token"]
        yun = YunCore(token, user.device_id, user.device_name, user.uuid, "", utc,
                     school_host, school_id, app_edition, md5key, platform_str,
                     public_key, private_key, cipherkey, cipherkeyencrypted, {})
                     
        success, data = await yun.get_terms()
        if not success:
            return JSONResponse({"success": False, "message": data})
            
        return JSONResponse({"success": True, "data": data, "token": token}) # optionally return token so the frontend doesn't login twice!
        
    except Exception as e:
        return JSONResponse({"success": False, "message": f"内部服务器异常: {str(e)}"})

@router.get("/api/users/{user_id}/history_by_term")
async def get_user_history_by_term_json(user_id: int, term_value: str, token: str, is_current: int = 0, term_name: str = "", db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    import time as _time
    import configparser
    from fastapi.responses import JSONResponse
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        return JSONResponse({"success": False, "message": "账户不存在"})
        
    config = models.get_or_create_system_config(db)
    if not config:
        return JSONResponse({"success": False, "message": "系统配置缺失"})

    school_host = getattr(user, "school_host", "")
    school_id = getattr(user, "school_id", "")
    from core.version import get_latest_app_version
    app_edition = await get_latest_app_version(db=db)
    md5key = config.yun_md5key
    platform_str = config.yun_platform
    
    public_key = config.yun_public_key
    private_key = config.yun_private_key
    cipherkey = config.yun_cipherkey
    cipherkeyencrypted = config.yun_cipherkey_encrypted
    
    try:
        from core.yun import YunCore
        yun = YunCore(token, user.device_id, user.device_name, user.uuid, "", str(int(_time.time())),
                     school_host, school_id, app_edition, md5key, platform_str,
                     public_key, private_key, cipherkey, cipherkeyencrypted, {})
                     
        success, data = await yun.get_term_history(term_value)
        if not success:
            return JSONResponse({"success": False, "message": data})
            
        if success and isinstance(data, list):
            for r in data:
                if isinstance(r, dict):
                    r["run_period"] = YunCore.classify_run_record_period(r)
            summary = YunCore.summarize_term_runs(data)
            # 只有确认为当前在读学期时，才同步更新用户的当前学期跑次统计
            if is_current == 1:
                try:
                    from datetime import datetime as _dt
                    user.current_qualified_runs = summary["effective_qualified"]
                    user.current_morning_runs = summary["morning_qualified"]
                    user.current_night_runs = summary["night_qualified"]
                    user.current_total_runs = summary["total_runs"]
                    user.term_qualified_minutes = qualified_minute_counts(data)
                    user.current_term_name = term_name or term_value
                    user.term_runs_updated_at = _dt.now()
                    user.term_sync_status = "success"
                    user.term_sync_error = ""
                    db.commit()
                except Exception:
                    pass
            return JSONResponse({"success": True, "data": data, "summary": summary})

        return JSONResponse({"success": True, "data": data})
        
    except Exception as e:
        return JSONResponse({"success": False, "message": f"内部服务器异常: {str(e)}"})

@router.get("/api/users/{user_id}/history_detail")
async def get_user_history_detail(user_id: int, term_value: str, run_id: str, token: str, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        return JSONResponse({"success": False, "message": "User not found."})
        
    config = models.get_or_create_system_config(db)
    if not config:
        return JSONResponse({"success": False, "message": "系统配置缺失"})

    school_host = getattr(user, "school_host", "")
    school_id = getattr(user, "school_id", "")
    from core.version import get_latest_app_version
    app_edition = await get_latest_app_version(db=db)
    md5key = config.yun_md5key
    platform_str = config.yun_platform
    
    public_key = config.yun_public_key
    private_key = config.yun_private_key
    cipherkey = config.yun_cipherkey
    cipherkeyencrypted = config.yun_cipherkey_encrypted
    
    try:
        from core.yun import YunCore
        import time as _time
        yun = YunCore(token, user.device_id, user.device_name, user.uuid, "", str(int(_time.time())),
                     school_host, school_id, app_edition, md5key, platform_str,
                     public_key, private_key, cipherkey, cipherkeyencrypted, {})
                     
        success, data = await yun.get_run_detail(run_id, term_value)
        if not success:
            return JSONResponse({"success": False, "message": str(data)})
            
        return JSONResponse({"success": True, "data": data})
        
    except Exception as e:
        return JSONResponse({"success": False, "message": f"内部服务器异常: {str(e)}"})
