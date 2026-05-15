import os

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from web import models
from web.database import get_db
from web.dependencies import check_admin
from web.routers.common import SYSTEM_LOG_PATH

router = APIRouter()

@router.post("/api/logs/clear")
async def clear_system_logs(_: bool = Depends(check_admin)):
    import os
    from fastapi.responses import JSONResponse
    try:
        log_path = SYSTEM_LOG_PATH
        if os.path.exists(log_path):
            with open(log_path, "w", encoding="utf-8") as f:
                f.write("")
        return JSONResponse({"success": True})
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)})

@router.post("/api/users/{user_id}/logs/clear")
async def clear_local_user_logs(user_id: int, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    from fastapi.responses import JSONResponse
    try:
        user = db.query(models.User).filter(models.User.id == user_id).first()
        if user:
            for log in user.run_logs:
                db.delete(log)
            db.commit()
        return JSONResponse({"success": True})
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)})

@router.get("/api/logs/stream")
async def stream_logs_json(_: bool = Depends(check_admin)):
    log_path = SYSTEM_LOG_PATH
    if not os.path.exists(log_path):
        return {"success": True, "data": "暂无系统日志..."}
        
    try:
        # 读取最后 1000 行，提供更充裕的网页端查看量
        with open(log_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
            return {"success": True, "data": "".join(lines[-1000:])}
    except Exception as e:
        return {"success": False, "data": f"读取日志错误: {e}"}

@router.get("/api/users/{user_id}/local_logs")
async def get_user_local_logs(user_id: int, limit: int = 50, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    logs = db.query(models.RunLog).filter(models.RunLog.user_id == user_id).order_by(models.RunLog.id.desc()).limit(limit).all()
    data = []
    for l in logs:
        data.append({
            "id": l.id,
            "status": l.status,
            "run_time": l.run_time.strftime("%Y-%m-%d %H:%M:%S") if l.run_time else "",
            "message": l.message
        })
    return {"success": True, "data": data}
