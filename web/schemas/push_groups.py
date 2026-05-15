from typing import List

from pydantic import BaseModel

class PushGroupSchema(BaseModel):
    name: str
    qq_number: str
    qq_notify_type: str
    user_ids: List[int] = []

class TestPushSchema(BaseModel):
    qq_number: str
    qq_notify_type: str
