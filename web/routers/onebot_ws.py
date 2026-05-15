import hmac
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from notifications.qq_bot import manager
from web import models
from web.database import SessionLocal

router = APIRouter()
logger = logging.getLogger(__name__)


def _get_qq_bot_access_token() -> str:
    db = SessionLocal()
    try:
        config = models.get_or_create_system_config(db)
        return (config.qq_bot_access_token or "").strip() if config else ""
    finally:
        db.close()


def _get_ws_token_candidates(websocket: WebSocket) -> list[str]:
    candidates = []

    authorization = (websocket.headers.get("authorization") or "").strip()
    if authorization:
        if authorization.lower().startswith("bearer "):
            candidates.append(authorization[7:].strip())
        else:
            candidates.append(authorization)

    for param_name in ("access_token", "token"):
        token = websocket.query_params.get(param_name)
        if token:
            candidates.append(token.strip())

    return [token for token in candidates if token]


def _is_qq_bot_ws_authorized(websocket: WebSocket, expected_token: str) -> bool:
    if not expected_token:
        return True

    return any(
        hmac.compare_digest(candidate, expected_token)
        for candidate in _get_ws_token_candidates(websocket)
    )

@router.websocket("/ws/qqbot")
async def qqbot_ws(websocket: WebSocket):
    expected_token = _get_qq_bot_access_token()
    if not _is_qq_bot_ws_authorized(websocket, expected_token):
        logger.warning("Rejected OneBot reverse WS connection: invalid access token.")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await manager.connect(websocket)
    try:
        while True:
            data = await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
