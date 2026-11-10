from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from web import models
from web.database import get_db
from web.dependencies import check_admin
from web.schemas.settings import SystemConfigUpdate

router = APIRouter()


def _normalise_coord_drift_meters(value: float) -> float:
    try:
        meters = float(value)
    except (TypeError, ValueError):
        return 3.0
    if meters != meters or meters < 0:
        return 3.0
    return min(meters, 15.0)


@router.get("/api/settings")
async def get_settings(db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    config = models.get_or_create_system_config(db)
    if not config:
        return {"success": False, "message": "配置未初始化"}
    return {"success": True, "data": config}

@router.post("/api/settings")
async def save_settings(data: SystemConfigUpdate, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    config = models.get_or_create_system_config(db)
    if not config:
        config = models.SystemConfig()
        db.add(config)
    
    # WebAdmin
    config.web_admin_username = data.web_admin_username
    config.web_admin_password = data.web_admin_password
    
    # QQBot (接入QQ开放平台机器人)
    if data.qq_bot_app_id is not None:
        config.qq_bot_app_id = (data.qq_bot_app_id or "").strip()
    if data.qq_bot_app_secret is not None:
        config.qq_bot_app_secret = (data.qq_bot_app_secret or "").strip()
    
    # TGBot
    if data.tg_bot_token is not None:
        config.tg_bot_token = (data.tg_bot_token or "").strip()
    if data.tg_bot_proxy is not None:
        config.tg_bot_proxy = (data.tg_bot_proxy or "").strip()
    
    # Yun
    config.yun_public_key = data.yun_public_key
    config.yun_private_key = data.yun_private_key
    config.yun_cipherkey = data.yun_cipherkey
    config.yun_cipherkey_encrypted = data.yun_cipherkey_encrypted
    config.yun_md5key = data.yun_md5key
    config.yun_platform = data.yun_platform
    if data.yun_app_edition is not None:
        config.yun_app_edition = data.yun_app_edition
    config.yun_school_login_url = data.yun_school_login_url
    
    # Run
    config.run_cadence_min_offset = data.run_cadence_min_offset
    config.run_cadence_max_offset = data.run_cadence_max_offset
    config.run_split_count = data.run_split_count
    config.run_strides = data.run_strides
    config.run_enable_coord_drift = data.run_enable_coord_drift
    config.run_coord_drift_meters = _normalise_coord_drift_meters(data.run_coord_drift_meters)
    config.run_enable_duration_random = data.run_enable_duration_random
    config.run_enable_cadence_random = data.run_enable_cadence_random
    
    db.commit()
    return {"success": True}
