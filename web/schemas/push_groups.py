from typing import List, Optional

from pydantic import BaseModel

class PushGroupSchema(BaseModel):
    name: str
    qq_number: str
    qq_notify_type: str
    user_ids: List[int] = []
    qq_bot_app_id: Optional[str] = None
    qq_bot_app_secret: Optional[str] = None
    tg_bot_token: Optional[str] = None
    tg_bot_proxy: Optional[str] = None

class TestPushSchema(BaseModel):
    qq_number: str
    qq_notify_type: str
