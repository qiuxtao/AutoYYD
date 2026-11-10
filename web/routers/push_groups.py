from fastapi import APIRouter, Depends, Form
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from web import models
from web.database import get_db
from web.dependencies import check_admin
from web.schemas.push_groups import PushGroupSchema, TestPushSchema

router = APIRouter()

@router.post("/test_qq_notify")
async def test_qq_notify(
    qq_number: str = Form(...),
    qq_notify_type: str = Form("private"),
    _: bool = Depends(check_admin)
):
    if not qq_number:
        return JSONResponse({"success": False, "message": "推送目标 OpenID 为空"})
        
    try:
        from notifications.qq_bot import send_private_msg_async, send_group_msg_async
        msg = "✅ 这是一条来自云运动控制台的测试推送消息。"
        if qq_notify_type == "group":
            success, detail = await send_group_msg_async(qq_number, msg)
        else:
            success, detail = await send_private_msg_async(qq_number, msg)
        if not success:
            return JSONResponse({"success": False, "message": f"QQ开放平台机器人推送失败: {detail}"})
        return JSONResponse({"success": True, "message": "QQ开放平台机器人测试推送发送成功！"})
    except Exception as e:
        return JSONResponse({"success": False, "message": f"测试推送异常: {e}"})

def _sync_credentials_if_present(data: PushGroupSchema, db: Session):
    config = models.get_or_create_system_config(db)
    changed = False
    if data.qq_bot_app_id is not None:
        config.qq_bot_app_id = data.qq_bot_app_id.strip()
        changed = True
    if data.qq_bot_app_secret is not None:
        config.qq_bot_app_secret = data.qq_bot_app_secret.strip()
        changed = True
    if data.tg_bot_token is not None:
        config.tg_bot_token = data.tg_bot_token.strip()
        changed = True
    if data.tg_bot_proxy is not None:
        config.tg_bot_proxy = data.tg_bot_proxy.strip()
        changed = True
    return changed

@router.post("/api/push_groups")
async def create_push_group(data: PushGroupSchema, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    group = models.PushGroup(name=data.name, qq_number=data.qq_number.strip(), qq_notify_type=data.qq_notify_type)
    db.add(group)
    db.flush()
    if data.user_ids:
        db.query(models.User).filter(models.User.id.in_(data.user_ids)).update({models.User.push_group_id: group.id}, synchronize_session=False)
    _sync_credentials_if_present(data, db)
    db.commit()
    return {"success": True}

@router.put("/api/push_groups/{group_id}")
async def update_push_group(group_id: int, data: PushGroupSchema, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    group = db.query(models.PushGroup).filter(models.PushGroup.id == group_id).first()
    if not group: return {"success": False, "msg": "未找到"}
    group.name = data.name
    group.qq_number = data.qq_number.strip()
    group.qq_notify_type = data.qq_notify_type
    
    # Update foreign keys
    db.query(models.User).filter(models.User.push_group_id == group.id).update({models.User.push_group_id: None}, synchronize_session=False)
    if data.user_ids:
        db.query(models.User).filter(models.User.id.in_(data.user_ids)).update({models.User.push_group_id: group.id}, synchronize_session=False)
        
    _sync_credentials_if_present(data, db)
    db.commit()
    return {"success": True}
    
@router.delete("/api/push_groups/{group_id}")
async def delete_push_group(group_id: int, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    group = db.query(models.PushGroup).filter(models.PushGroup.id == group_id).first()
    if group:
        # 解绑相关用户
        db.query(models.User).filter(models.User.push_group_id == group_id).update({models.User.push_group_id: None})
        db.delete(group)
        db.commit()
    return {"success": True}

@router.post("/api/push_groups/test")
async def test_push_group(data: TestPushSchema, _: bool = Depends(check_admin)):
    target = (data.qq_number or "").strip()
    if not target:
        return {"success": False, "msg": "推送目标标识为空"}

    try:
        if data.qq_notify_type == "tgbot":
            from notifications.tg_bot import _send_tg_message, get_tg_config
            tg_token, tg_proxy = get_tg_config()
            if not tg_token:
                return {"success": False, "msg": "系统设置中未配置 Telegram Bot Token"}
            success, message = _send_tg_message(target, tg_token, "✅ 这是一条来自云运动控制台的测试推送消息。", tg_proxy)
            if not success:
                return {"success": False, "msg": message}
        else:
            from notifications.qq_bot import send_private_msg_async, send_group_msg_async
            msg = "✅ 这是一条来自云运动控制台的测试推送消息。"
            if data.qq_notify_type == "group":
                success, message = await send_group_msg_async(target, msg)
            else:
                success, message = await send_private_msg_async(target, msg)
            if not success:
                return {"success": False, "msg": message}
        return {"success": True}
    except Exception as e:
        return {"success": False, "msg": str(e)}
