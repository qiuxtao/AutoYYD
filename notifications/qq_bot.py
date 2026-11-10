# -*- coding: utf-8 -*-
"""接入QQ开放平台机器人 (QQ Open Platform OpenAPI) 消息推送模块"""
import asyncio
import json
import logging
import time
import urllib.request
import urllib.error
from typing import Optional, Tuple

import requests

from web.database import SessionLocal
from web.models import SystemConfig

logger = logging.getLogger(__name__)

API_BASE = "https://api.sgroup.qq.com"
TOKEN_URL = "https://bots.qq.com/app/getAppAccessToken"

# 内存级 Access Token 缓存
_TOKEN_CACHE = {
    "access_token": "",
    "expires_at": 0,
    "app_id": "",
    "client_secret": ""
}


def get_qq_bot_config() -> Tuple[str, str]:
    """读取数据库中的QQ开放平台机器人 AppID 与 AppSecret"""
    db = SessionLocal()
    try:
        config = db.query(SystemConfig).first()
        app_id = (getattr(config, "qq_bot_app_id", None) or "").strip() if config else ""
        app_secret = (getattr(config, "qq_bot_app_secret", None) or "").strip() if config else ""
        return app_id, app_secret
    finally:
        db.close()


def get_access_token(force_refresh: bool = False) -> Tuple[Optional[str], Optional[str]]:
    """获取或刷新QQ开放平台机器人的 OpenAPI Access Token。
    
    Returns:
        (access_token, None) 成功
        (None, error_message) 失败
    """
    app_id, app_secret = get_qq_bot_config()
    if not app_id or not app_secret:
        return None, "系统设置中未配置QQ开放平台机器人 AppID 或 AppSecret"

    now = time.time()
    # 检查缓存是否有效 (提前 5 分钟刷新)
    if (not force_refresh and 
        _TOKEN_CACHE["access_token"] and 
        _TOKEN_CACHE["app_id"] == app_id and 
        _TOKEN_CACHE["client_secret"] == app_secret and 
        now < _TOKEN_CACHE["expires_at"] - 300):
        return _TOKEN_CACHE["access_token"], None

    payload = {
        "appId": app_id,
        "clientSecret": app_secret
    }
    try:
        resp = requests.post(TOKEN_URL, json=payload, timeout=10)
        res_json = resp.json()
        if resp.status_code == 200 and "access_token" in res_json:
            token = res_json["access_token"]
            expires_in = int(res_json.get("expires_in", 7200))
            _TOKEN_CACHE["access_token"] = token
            _TOKEN_CACHE["expires_at"] = now + expires_in
            _TOKEN_CACHE["app_id"] = app_id
            _TOKEN_CACHE["client_secret"] = app_secret
            return token, None
        else:
            err_msg = res_json.get("message") or resp.text
            return None, f"获取QQ开放平台机器人 Access Token 失败: {err_msg}"
    except Exception as e:
        logger.error(f"QQBot get_access_token error: {e}")
        return None, f"请求QQ开放平台机器人鉴权服务异常: {e}"


def _format_qq_api_error(resp_status: int, text: str) -> str:
    """格式化QQ开放平台机器人 API 错误响应，附带排查建议"""
    try:
        data = json.loads(text)
        code = data.get("code")
        msg = data.get("message", "")

        if code == 40034105:
            return "主动消息失败 (40034105): 手机 QQ 群聊内未开启『允许机器人主动在群聊内发言』或开放平台未开通主动推送权限。"
        if code in (11321, 40011036):
            return f"群聊标识无效 ({code}): 请确保填写的是目标群聊专属的 group_openid，而非普通纯数字 QQ 群聊号。"
        if code == 11292:
            return f"环境错误 ({code}): 沙箱环境无法访问正式资源，请确认机器人工作在正式环境。"
        return f"QQ开放平台 API 返回错误 [{resp_status} | code:{code}]: {msg}"
    except Exception:
        return f"QQ开放平台 API 请求失败 [{resp_status}]: {text[:200]}"


def send_group_msg(group_openid: str, message: str) -> Tuple[bool, str]:
    """向指定 QQ 群聊主动推送文本消息。
    
    Args:
        group_openid: 目标群聊在机器人视角的唯一 openid (非纯数字群聊号)
        message: 推送文本内容
    """
    group_openid = (group_openid or "").strip()
    if not group_openid:
        return False, "目标群聊 group_openid 为空"

    token, err = get_access_token()
    if not token:
        return False, err

    url = f"{API_BASE}/v2/groups/{group_openid}/messages"
    payload = {
        "content": message,
        "msg_type": 0  # 纯文本
    }
    headers = {
        "Authorization": f"QQBot {token}",
        "Content-Type": "application/json"
    }

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=10)
        if resp.status_code == 200:
            logger.info(f"QQBot group message successfully pushed to {group_openid}")
            return True, "QQ 机器人群聊消息已发送"
        
        # 遇 Token 失效重试一次
        if resp.status_code == 401:
            token, err = get_access_token(force_refresh=True)
            if token:
                headers["Authorization"] = f"QQBot {token}"
                retry_resp = requests.post(url, json=payload, headers=headers, timeout=10)
                if retry_resp.status_code == 200:
                    return True, "QQ 机器人群聊消息已发送"
                return False, _format_qq_api_error(retry_resp.status_code, retry_resp.text)

        err_detail = _format_qq_api_error(resp.status_code, resp.text)
        logger.error(f"QQBot push group error: {err_detail}")
        return False, err_detail
    except Exception as e:
        logger.error(f"QQBot push group request exception: {e}")
        return False, f"网络请求异常: {e}"


def send_private_msg(openid: str, message: str) -> Tuple[bool, str]:
    """向指定用户单聊主动推送文本消息。
    
    Args:
        openid: 用户在机器人视角的唯一 openid (非纯数字 QQ 号)
        message: 推送文本内容
    """
    openid = (openid or "").strip()
    if not openid:
        return False, "目标用户 openid 为空"

    token, err = get_access_token()
    if not token:
        return False, err

    url = f"{API_BASE}/v2/users/{openid}/messages"
    payload = {
        "content": message,
        "msg_type": 0
    }
    headers = {
        "Authorization": f"QQBot {token}",
        "Content-Type": "application/json"
    }

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=10)
        if resp.status_code == 200:
            logger.info(f"QQBot user message successfully pushed to {openid}")
            return True, "QQ 机器人私聊消息已发送"
        
        if resp.status_code == 401:
            token, err = get_access_token(force_refresh=True)
            if token:
                headers["Authorization"] = f"QQBot {token}"
                retry_resp = requests.post(url, json=payload, headers=headers, timeout=10)
                if retry_resp.status_code == 200:
                    return True, "QQ 机器人私聊消息已发送"
                return False, _format_qq_api_error(retry_resp.status_code, retry_resp.text)

        err_detail = _format_qq_api_error(resp.status_code, resp.text)
        logger.error(f"QQBot push private error: {err_detail}")
        return False, err_detail
    except Exception as e:
        logger.error(f"QQBot push private request exception: {e}")
        return False, f"网络请求异常: {e}"


async def send_group_msg_async(group_openid: str, message: str) -> Tuple[bool, str]:
    """异步包装器：向指定 QQ 群主动推送消息"""
    return await asyncio.to_thread(send_group_msg, group_openid, message)


async def send_private_msg_async(openid: str, message: str) -> Tuple[bool, str]:
    """异步包装器：向指定用户私聊主动推送消息"""
    return await asyncio.to_thread(send_private_msg, openid, message)


def notify_run_success(
    target_id: str,
    notify_type: str,
    username: str,
    mileage: float,
    time_minutes: float,
    raw_res: str = "",
    face_info: str = ""
):
    """向QQ开放平台机器人通道推送打卡成功结果"""
    if not target_id:
        return
    face_line = f"\n📸 人脸核验: {face_info}" if face_info else ""
    msg = f"✅ 【云运动打卡成功】\n👤 账号: {username}\n🏃 距离: {mileage} 公里\n⏱️ 用时: {time_minutes:.1f} 分钟{face_line}\n{raw_res}"
    
    if notify_type == "group":
        ok, reason = send_group_msg(target_id, msg)
    else:
        ok, reason = send_private_msg(target_id, msg)
        
    if not ok:
        logger.error(f"QQ开放平台机器人推送成功战报失败 [{target_id}]: {reason}")


def notify_run_failed(
    target_id: str,
    notify_type: str,
    username: str,
    reason: str,
    face_info: str = ""
):
    """向QQ开放平台机器人通道推送打卡失败结果"""
    if not target_id:
        return
    face_line = f"\n📸 人脸核验: {face_info}" if face_info else ""
    msg = f"❌ 【云运动打卡失败】\n👤 账号: {username}{face_line}\n⚠️ 原因: {reason}"
    
    if notify_type == "group":
        ok, err = send_group_msg(target_id, msg)
    else:
        ok, err = send_private_msg(target_id, msg)
        
    if not ok:
        logger.error(f"QQ开放平台机器人推送失败提醒失败 [{target_id}]: {err}")
