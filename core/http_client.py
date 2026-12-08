from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
import json
import re
import weakref
from typing import Any, AsyncIterator

import httpx

_ORIGINAL_ASYNC_CLIENT = httpx.AsyncClient
_DEFAULT_USER_AGENT = "okhttp/4.9.1"
_MAX_SESSION_JARS = 256

_SENSITIVE_KEYS = {
    "token", "password", "appsecret", "cipherkey", "cipherkeyencrypted",
    "content", "facebasedata", "map_key", "md5key", "privatekey", "sign",
    "recordfacedata",
}

SessionKey = tuple[str, str, str]

_COOKIE_JARS: OrderedDict[SessionKey, httpx.Cookies] = OrderedDict()
_LOOP_CLIENTS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    OrderedDict[SessionKey, httpx.AsyncClient],
] = weakref.WeakKeyDictionary()


def make_session_key(
    school_host: str = "",
    school_id: str = "",
    device_key: str = "",
) -> SessionKey:
    """规范化账号/端点会话键，确保 AuthManager 与 YunCore 共用同一 Cookie 会话。"""
    host = (school_host or "").strip().rstrip("/").lower()
    return (host, str(school_id or "").strip(), str(device_key or "").strip())


def build_yun_headers(
    *,
    token: str = "",
    device_id: str = "",
    device_name: str = "",
    version: str = "",
    sys_version: str = "",
    platform: str = "android",
    uuid: str = "",
    utc: str = "",
    sign: str = "",
) -> dict[str, str]:
    """构造与 APK OkHttp 应用拦截器一致的请求头集合及顺序。"""
    return {
        "Content-Type": "application/json",
        "token": str(token or ""),
        "isApp": "app",
        "deviceId": str(device_id or ""),
        "deviceName": str(device_name or ""),
        "version": str(version or ""),
        "sysVersion": str(sys_version or ""),
        "platform": str(platform or "android"),
        "uuid": str(uuid or ""),
        "utc": str(utc or ""),
        "sign": str(sign or ""),
    }


def _redact_json(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: ("***" if str(k).lower() in _SENSITIVE_KEYS else _redact_json(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact_json(item) for item in obj]
    return obj


def _extract_waf_trace_id(text: str) -> str:
    m = re.search(r'"traceid"\s*:\s*"([A-Za-z0-9_-]{8,64})"', text)
    if m:
        return m.group(1)
    return ""


def format_http_error_detail(status_code: int, body_text: str = "", url: str = "") -> str:
    """格式化非 200 响应与阿里云 WAF 拦截响应为简明、脱敏的可读提示。"""
    text = (body_text or "").strip()
    lower = text.lower()
    is_aliyun_waf = (
        "errors.aliyun.com" in lower
        or ("renderdata" in lower and "traceid" in lower)
        or "可能对网站造成安全威胁" in text
        or "your request has been blocked" in lower
    )
    if is_aliyun_waf:
        trace_id = _extract_waf_trace_id(text)
        trace_suffix = f", traceid={trace_id}" if trace_id else ""
        return f"HTTP {status_code} 拦截 (阿里云 WAF 风控阻断{trace_suffix})"

    if text.startswith("{") or text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                code = parsed.get("code")
                msg = parsed.get("msg") or parsed.get("message")
                if code is not None or msg:
                    msg_text = str(msg or "").strip()
                    return f"HTTP {status_code} (code={code}, msg={msg_text[:120]})"
            redacted = json.dumps(_redact_json(parsed), ensure_ascii=False)
            return f"HTTP {status_code}: {redacted[:120]}"
        except ValueError:
            pass

    if status_code == 405 and (not text or "<html" in lower or "not allowed" in lower):
        return "HTTP 405 Not Allowed (疑似网关/WAF 阻断)"

    if "<html" in lower or "<!doctype" in lower:
        plain = re.sub(r"<style[\s\S]*?</style>|<script[\s\S]*?</script>", " ", text, flags=re.IGNORECASE)
        plain = re.sub(r"<[^>]+>", " ", plain)
        plain = re.sub(r"\s+", " ", plain).strip()
        if plain:
            return f"HTTP {status_code}: {plain[:120]}"
        return f"HTTP {status_code} (HTML 响应 {len(text)}B)"

    compact = re.sub(r"\s+", " ", text).strip()
    if compact:
        return f"HTTP {status_code}: {compact[:120]}"
    return f"HTTP {status_code}"


def clear_http_sessions() -> None:
    """清理内存中的 CookieJar 与事件循环客户端缓存（用于测试隔离）。"""
    _COOKIE_JARS.clear()
    _LOOP_CLIENTS.clear()


def get_session_cookies(session_key: SessionKey) -> httpx.Cookies | None:
    """返回指定会话当前持有的 Cookies（只读查看/测试用）。"""
    return _COOKIE_JARS.get(session_key)


def _touch_cookie_jar(session_key: SessionKey) -> httpx.Cookies:
    jar = _COOKIE_JARS.get(session_key)
    if jar is None:
        jar = httpx.Cookies()
        _COOKIE_JARS[session_key] = jar
    _COOKIE_JARS.move_to_end(session_key)
    while len(_COOKIE_JARS) > _MAX_SESSION_JARS:
        _COOKIE_JARS.popitem(last=False)
    return jar


def _create_native_client(cookies: httpx.Cookies) -> httpx.AsyncClient:
    client = _ORIGINAL_ASYNC_CLIENT(cookies=cookies)
    client.headers.clear()
    client.headers.update({
        "User-Agent": _DEFAULT_USER_AGENT,
        "Accept-Encoding": "gzip",
    })
    return client


@asynccontextmanager
async def yun_async_client(
    session_key: SessionKey,
    *,
    ephemeral: bool = False,
) -> AsyncIterator[httpx.AsyncClient]:
    """获取对齐真机特征且共享持久化 CookieJar（如 acw_tc）的 httpx.AsyncClient。

    当检测到 httpx.AsyncClient 已被测试 monkeypatch 时，自动退回调用被替换的构造器。
    """
    if httpx.AsyncClient is not _ORIGINAL_ASYNC_CLIENT:
        async with httpx.AsyncClient() as mocked_client:
            yield mocked_client
        return

    if ephemeral:
        client = _create_native_client(httpx.Cookies())
        try:
            yield client
        finally:
            await client.aclose()
        return

    loop = asyncio.get_running_loop()
    loop_pool = _LOOP_CLIENTS.get(loop)
    if loop_pool is None:
        loop_pool = OrderedDict()
        _LOOP_CLIENTS[loop] = loop_pool

    client = loop_pool.get(session_key)
    if client is None or client.is_closed:
        jar = _touch_cookie_jar(session_key)
        client = _create_native_client(jar)
        loop_pool[session_key] = client
    loop_pool.move_to_end(session_key)

    evicted: list[httpx.AsyncClient] = []
    while len(loop_pool) > _MAX_SESSION_JARS:
        _, old_client = loop_pool.popitem(last=False)
        if not old_client.is_closed:
            evicted.append(old_client)
    for old_client in evicted:
        await old_client.aclose()

    try:
        yield client
    finally:
        # httpx.AsyncClient(cookies=jar) 会复制一份 Cookies，需同步回写最新 CookieJar
        _COOKIE_JARS[session_key] = client.cookies
        _COOKIE_JARS.move_to_end(session_key)
        while len(_COOKIE_JARS) > _MAX_SESSION_JARS:
            _COOKIE_JARS.popitem(last=False)
