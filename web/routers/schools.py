# -*- coding: utf-8 -*-
"""学校数据路由管理模块。

提供全国各高校云运动端点与基本信息查询。
运行策略：
1. 内存运行时缓存（避免单次运行期间重复打扰云端接口）
2. 动态向云运动官方接口请求最新高校列表
3. 数据库已有用户学校兜底融合（保证已配置账号在列表永远可见）
注：archives/schools.json 为开发与版本归档的最新静态留档，运行时不主动调用读取。
"""
import logging
from typing import List, Dict, Any
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from web import models
from web.database import get_db
from web.dependencies import check_admin

logger = logging.getLogger(__name__)

router = APIRouter()

GLOBAL_SCHOOLS_CACHE: List[Dict[str, Any]] = []


async def load_schools_cache(db: Session, force_refresh: bool = False) -> List[Dict[str, Any]]:
    """加载学校列表（纯内存机制，不生成或读取本地磁盘缓存文件）。

    策略：
    - 若内存中已有数据且不强制刷新，直接返回；
    - 动态从云运动官方网络接口拉取最新高校列表；
    - 合并数据库中已有用户所配置的学校，确保用户绑定的学校永远可见；
    - 本地静态留档 (archives/schools.json) 仅作存档，运行时不调用。
    """
    global GLOBAL_SCHOOLS_CACHE

    if GLOBAL_SCHOOLS_CACHE and not force_refresh:
        return GLOBAL_SCHOOLS_CACHE

    loaded_schools: List[Dict[str, Any]] = []

    # 1. 尝试从云运动官方接口实时获取
    config = models.get_or_create_system_config(db)
    if config:
        from core.version import get_latest_app_version
        app_edition = await get_latest_app_version(db=db)
        cipherkey = config.yun_cipherkey
        cipherkeyencrypted = config.yun_cipherkey_encrypted
        md5key = config.yun_md5key
        from core.yun import YunCore
        try:
            suc, res = await YunCore.get_global_schools(app_edition, cipherkey, cipherkeyencrypted, md5key)
            if suc and isinstance(res, list) and len(res) > 0:
                loaded_schools = res
                logger.info(f"成功从云运动官方接口获取学校列表，共 {len(loaded_schools)} 所。")
        except Exception as e:
            logger.warning(f"从云运动官方接口获取学校列表异常: {e}")

    # 2. 从数据库 User 表兜底扫描已存在但不在列表中的学校
    try:
        existing_users = db.query(models.User).filter(models.User.school_id.isnot(None)).all()
        known_ids = {str(s.get("schoolId", "")) for s in loaded_schools if s.get("schoolId")}
        for u in existing_users:
            if u.school_id and str(u.school_id) not in known_ids:
                fallback_item = {
                    "schoolId": str(u.school_id),
                    "schoolCode": str(u.school_id),
                    "schoolName": u.school_name or f"学校 #{u.school_id}",
                    "schoolUrl": u.school_host or "https://sports.aiyyd.com:8000/"
                }
                loaded_schools.append(fallback_item)
                known_ids.add(str(u.school_id))
    except Exception as e:
        logger.warning(f"扫描已有用户学校兜底异常: {e}")

    if loaded_schools:
        GLOBAL_SCHOOLS_CACHE = loaded_schools

    return GLOBAL_SCHOOLS_CACHE


@router.get("/api/schools")
async def get_schools_api(
    refresh: bool = False,
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    """获取云运动支持的高校列表。"""
    schools = await load_schools_cache(db, force_refresh=refresh)
    return JSONResponse({
        "success": True,
        "count": len(schools),
        "data": schools
    })
