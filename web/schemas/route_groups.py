from pydantic import BaseModel

class RouteGroupCreate(BaseModel):
    name: str


class RouteSaveReq(BaseModel):
    filename: str
    content: dict

class RouteRenameReq(BaseModel):
    new_name: str

class GroupRenameReq(BaseModel):
    new_name: str
