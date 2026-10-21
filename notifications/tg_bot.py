import logging
import requests
from web.database import SessionLocal
from web.models import SystemConfig

logger = logging.getLogger(__name__)

def get_tg_config():
    """读取 Telegram 配置信息"""
    db = SessionLocal()
    config = db.query(SystemConfig).first()
    token = config.tg_bot_token if config else ""
    proxy = config.tg_bot_proxy if config else ""
    db.close()
    return token, proxy

def notify_run_success(chat_id: str, notify_type: str, username: str, mileage: float, time_minutes: float, raw_res: str = "", face_info: str = ""):
    tg_token, tg_proxy = get_tg_config()
    if not tg_token:
        logger.warning("Telegram Bot Token is not configured in config.ini [TGBot].")
        return
    face_line = f"\n📸 人脸核验: {face_info}" if face_info else ""
    text = f"✅ 【云运动打卡成功】\n👤 账号: {username}\n🏃 距离: {mileage} 公里\n⏱️ 用时: {time_minutes:.1f} 分钟{face_line}\n{raw_res}"
    success, message = _send_tg_message(chat_id, tg_token, text, tg_proxy)
    if not success:
        logger.error(f"Telegram notification failed: {message}")

def notify_run_failed(chat_id: str, notify_type: str, username: str, msg: str, face_info: str = ""):
    tg_token, tg_proxy = get_tg_config()
    if not tg_token:
        logger.warning("Telegram Bot Token is not configured in config.ini [TGBot].")
        return
    face_line = f"\n📸 人脸核验: {face_info}" if face_info else ""
    text = f"❌ 【云运动打卡失败】\n👤 账号: {username}{face_line}\n⚠️ 原因: {msg}"
    success, message = _send_tg_message(chat_id, tg_token, text, tg_proxy)
    if not success:
        logger.error(f"Telegram notification failed: {message}")
    
def _send_tg_message(chat_id: str, tg_token: str, text: str, proxy: str = ""):
    url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text
    }
    
    proxies = None
    if proxy:
        proxies = {
            "http": proxy,
            "https": proxy
        }
    
    try:
        resp = requests.post(url, json=payload, timeout=10, proxies=proxies)
        if resp.status_code == 200:
            logger.info(f"Telegram notification sent successfully to {chat_id}")
            return True, "Telegram 消息已发送"
        else:
            error_message = _format_tg_error(resp)
            logger.error(f"Telegram API Error: {error_message}")
            return False, error_message
    except Exception as e:
        logger.error(f"Failed to push to Telegram: {e}")
        return False, str(e)


def _format_tg_error(resp):
    try:
        data = resp.json()
        description = data.get("description")
        if description:
            return f"Telegram API 返回 {resp.status_code}: {description}"
    except Exception:
        pass

    text = (resp.text or "").strip()
    if text:
        return f"Telegram API 返回 {resp.status_code}: {text[:300]}"
    return f"Telegram API 返回 {resp.status_code}"
