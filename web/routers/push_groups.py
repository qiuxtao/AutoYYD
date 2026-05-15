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
        return JSONResponse({"success": False, "message": "无 QQ 号"})
        
    try:
        from notifications.qq_bot import send_private_msg_async, send_group_msg_async
        msg = "✅ 这是一条来自云运动控制台的测试推送消息。"
        if qq_notify_type == "group":
            success = await send_group_msg_async(qq_number, msg)
        else:
            success = await send_private_msg_async(qq_number, msg)
        if not success:
            return JSONResponse({"success": False, "message": "未连接可用的 OneBot 反向 WebSocket 客户端，或消息投递失败"})
        return JSONResponse({"success": True, "message": "测试推送发送成功"})
    except Exception as e:
        return JSONResponse({"success": False, "message": f"测试推送失败: {e}"})

@router.post("/api/push_groups")
async def create_push_group(data: PushGroupSchema, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    group = models.PushGroup(name=data.name, qq_number=data.qq_number, qq_notify_type=data.qq_notify_type)
    db.add(group)
    db.flush()
    if data.user_ids:
        db.query(models.User).filter(models.User.id.in_(data.user_ids)).update({models.User.push_group_id: group.id}, synchronize_session=False)
    db.commit()
    return {"success": True}

@router.put("/api/push_groups/{group_id}")
async def update_push_group(group_id: int, data: PushGroupSchema, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    group = db.query(models.PushGroup).filter(models.PushGroup.id == group_id).first()
    if not group: return {"success": False, "msg": "未找到"}
    group.name = data.name
    group.qq_number = data.qq_number
    group.qq_notify_type = data.qq_notify_type
    
    # Update foreign keys
    db.query(models.User).filter(models.User.push_group_id == group.id).update({models.User.push_group_id: None}, synchronize_session=False)
    if data.user_ids:
        db.query(models.User).filter(models.User.id.in_(data.user_ids)).update({models.User.push_group_id: group.id}, synchronize_session=False)
        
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
    try:
        if data.qq_notify_type == "tgbot":
            from notifications.tg_bot import _send_tg_message, get_tg_config
            tg_token, tg_proxy = get_tg_config()
            if not tg_token:
                return {"success": False, "msg": "系统设置中未配置 Telegram Bot Token"}
            success, message = _send_tg_message(data.qq_number, tg_token, "✅ 这是一条来自云运动控制台的测试推送消息。", tg_proxy)
            if not success:
                return {"success": False, "msg": message}
        else:
            from notifications.qq_bot import send_private_msg_async, send_group_msg_async
            msg = "✅ 这是一条来自云运动控制台的测试推送消息。"
            if data.qq_notify_type == "group":
                success = await send_group_msg_async(data.qq_number, msg)
            else:
                success = await send_private_msg_async(data.qq_number, msg)
            if not success:
                return {"success": False, "msg": "未连接可用的 OneBot 反向 WebSocket 客户端，或消息投递失败"}
        return {"success": True}
    except Exception as e:
        return {"success": False, "msg": str(e)}
