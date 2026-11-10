import asyncio
import logging
import re
import time
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

# 当且仅当服务器处于极端无网络环境且数据库首次初始化时使用的保底版本
FALLBACK_APP_EDITION = "3.6.7"
DEFAULT_APP_EDITION = FALLBACK_APP_EDITION

_cached_app_edition: Optional[str] = None
_last_fetch_timestamp: float = 0.0
_CACHE_TTL_SECONDS = 3600.0  # 缓存1小时，避免非任务请求频繁刷应用商店

VERSION_PATTERN = re.compile(r"^\d+(?:\.\d+)+$")


def _is_valid_version(version: Optional[str]) -> bool:
    if not version or not isinstance(version, str):
        return False
    return bool(VERSION_PATTERN.match(version.strip()))


async def _fetch_from_app_store(client: httpx.AsyncClient, timeout: float) -> Optional[str]:
    """从 Apple App Store iTunes API 获取最新版本号"""
    url = "https://itunes.apple.com/lookup?bundleId=com.yunzhi.tiyu&country=cn"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    resp = await client.get(url, headers=headers, timeout=timeout)
    if resp.status_code == 200:
        data = resp.json()
        if data.get("resultCount", 0) > 0:
            ver = data["results"][0].get("version", "").strip()
            if _is_valid_version(ver):
                return ver
    return None


async def _fetch_from_xiaomi(client: httpx.AsyncClient, timeout: float) -> Optional[str]:
    """从小米应用商店网页获取最新版本号"""
    url = "https://app.mi.com/details?id=com.yunzhi.tiyu"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    resp = await client.get(url, headers=headers, timeout=timeout)
    if resp.status_code == 200:
        m = re.search(r"版本号[\s\S]*?<div[^>]*?>\s*([\d\.]+)\s*</div>", resp.text)
        if m:
            ver = m.group(1).strip()
            if _is_valid_version(ver):
                return ver
    return None


async def _fetch_from_qq(client: httpx.AsyncClient, timeout: float) -> Optional[str]:
    """从腾讯应用宝获取最新版本号"""
    url = "https://sj.qq.com/appdetail/com.yunzhi.tiyu"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    resp = await client.get(url, headers=headers, timeout=timeout)
    if resp.status_code == 200:
        m = re.search(r"AppInfo_version[^>]*>V(?:<!-- -->)?([0-9\.]+)", resp.text)
        if m:
            ver = m.group(1).strip()
            if _is_valid_version(ver):
                return ver
    return None


async def fetch_latest_app_edition(timeout: float = 6.0) -> Optional[str]:
    """
    顺序尝试多个公开渠道实时获取云运动最新版本号：
    1. Apple App Store 官方接口
    2. 小米应用商店
    3. 腾讯应用宝
    """
    global _cached_app_edition, _last_fetch_timestamp
    async with httpx.AsyncClient(follow_redirects=True) as client:
        # 1. Apple App Store
        try:
            ver = await _fetch_from_app_store(client, timeout=timeout)
            if ver:
                _cached_app_edition = ver
                _last_fetch_timestamp = time.time()
                return ver
        except Exception as e:
            logger.debug(f"从 App Store 获取版本号异常: {e}")

        # 2. 小米应用商店
        try:
            ver = await _fetch_from_xiaomi(client, timeout=timeout)
            if ver:
                _cached_app_edition = ver
                _last_fetch_timestamp = time.time()
                return ver
        except Exception as e:
            logger.debug(f"从小米应用商店获取版本号异常: {e}")

        # 3. 腾讯应用宝
        try:
            ver = await _fetch_from_qq(client, timeout=timeout)
            if ver:
                _cached_app_edition = ver
                _last_fetch_timestamp = time.time()
                return ver
        except Exception as e:
            logger.debug(f"从腾讯应用宝获取版本号异常: {e}")

    return None


def fetch_latest_app_edition_sync(timeout: float = 6.0) -> Optional[str]:
    """同步版本的版本号抓取（主要用于无事件循环的 CLI 工具）"""
    try:
        return asyncio.run(fetch_latest_app_edition(timeout=timeout))
    except Exception as e:
        logger.debug(f"同步获取最新版本号失败: {e}")
        return None


async def get_latest_app_version(db=None, force_refresh: bool = False, fallback_version: Optional[str] = None) -> str:
    """
    获取最新云运动版本号（全系统统一入口）：
    1. 若未强制刷新且缓存有效，直接返回内存缓存；
    2. 联网探测最新版本号，探测成功后若传入 db 则自动持久化；
    3. 若联网失败，优先降级使用数据库中已有的版本号；
    4. 兜底使用内存缓存或离线防御默认版本号。
    """
    global _cached_app_edition, _last_fetch_timestamp

    now = time.time()
    if not force_refresh and _cached_app_edition and (now - _last_fetch_timestamp < _CACHE_TTL_SECONDS):
        return _cached_app_edition

    fetched_ver = await fetch_latest_app_edition()
    if fetched_ver:
        if db is not None:
            try:
                from web import models
                config = models.get_or_create_system_config(db)
                if config and config.yun_app_edition != fetched_ver:
                    logger.info(f"云运动版本号已自动同步: {config.yun_app_edition} -> {fetched_ver}")
                    config.yun_app_edition = fetched_ver
                    db.commit()
            except Exception as e:
                logger.warning(f"持久化版本号至数据库失败: {e}")
        return fetched_ver

    # 降级：从数据库读取已保存的历史版本
    if db is not None:
        try:
            from web import models
            config = models.get_or_create_system_config(db)
            if config and config.yun_app_edition and _is_valid_version(config.yun_app_edition):
                _cached_app_edition = config.yun_app_edition
                return config.yun_app_edition
        except Exception:
            pass

    if _is_valid_version(_cached_app_edition):
        return _cached_app_edition

    if fallback_version and _is_valid_version(fallback_version):
        return fallback_version

    return FALLBACK_APP_EDITION


def get_latest_app_version_sync(db=None) -> str:
    """同步获取最新版本号"""
    global _cached_app_edition
    if _cached_app_edition and _is_valid_version(_cached_app_edition):
        return _cached_app_edition
    if db is not None:
        try:
            from web import models
            config = models.get_or_create_system_config(db)
            if config and config.yun_app_edition and _is_valid_version(config.yun_app_edition):
                _cached_app_edition = config.yun_app_edition
                return config.yun_app_edition
        except Exception:
            pass
    fetched = fetch_latest_app_edition_sync()
    if fetched:
        return fetched
    return FALLBACK_APP_EDITION


# 兼容原函数名
ensure_latest_app_edition = get_latest_app_version
