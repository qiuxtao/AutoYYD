import urllib.parse

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from web import models
from web.database import get_db
from web.dependencies import check_admin
from web.schemas.route_groups import GroupRenameReq, RouteGroupCreate, RouteRenameReq, RouteSaveReq
from web.services import route_groups as route_group_service

router = APIRouter()


def json_success(data=None):
    payload = {"success": True}
    if data is not None:
        payload["data"] = data
    return JSONResponse(payload)


def json_error(message: str):
    return JSONResponse({"success": False, "message": message})


@router.get("/api/route_groups")
async def list_route_groups(_: bool = Depends(check_admin)):
    try:
        return json_success(route_group_service.list_route_groups())
    except Exception as e:
        return json_error(f"获取路线组失败: {str(e)}")


@router.post("/api/route_groups")
async def create_route_group(req: RouteGroupCreate, _: bool = Depends(check_admin)):
    success, message = route_group_service.create_route_group(req.name)
    return json_success() if success else json_error(message)


@router.get("/api/route_groups/{group_name}")
async def list_routes_in_group(group_name: str, _: bool = Depends(check_admin)):
    if ".." in group_name:
        return json_error("非法的线路组名")

    group_path = route_group_service.route_group_path(group_name)
    if not group_path.exists():
        return json_error("线路组不存在")

    return json_success(route_group_service.list_routes_in_path(group_path))


@router.get("/api/route_groups/{group_name}/{filename}")
async def get_route_file_detail(group_name: str, filename: str, _: bool = Depends(check_admin)):
    success, message, data = route_group_service.get_route_detail(group_name, filename)
    return json_success(data) if success else json_error(message)


@router.post("/api/route_groups/{group_name}/save")
async def save_route_to_group(group_name: str, req: RouteSaveReq, _: bool = Depends(check_admin)):
    success, message = route_group_service.save_route_to_group(group_name, req.filename, req.content)
    return json_success() if success else json_error(message)


@router.post("/api/route_groups/{group_name}/rename_group")
async def rename_route_group(group_name: str, req: GroupRenameReq, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    old_name = urllib.parse.unquote(group_name)
    new_name = req.new_name.strip()
    if route_group_service.is_invalid_name(group_name) or route_group_service.is_invalid_name(new_name):
        return json_error("非法名称")

    old_path = route_group_service.route_group_path(old_name)
    new_path = route_group_service.route_group_path(new_name)
    if not old_path.exists():
        return json_error("原线路组不存在")
    if new_path.exists():
        return json_error("目标名称已存在")

    try:
        old_path.rename(new_path)
        db.query(models.Schedule).filter(models.Schedule.route_type == group_name).update({"route_type": new_name})
        db.commit()
        return json_success()
    except Exception as e:
        return json_error(str(e))


@router.post("/api/route_groups/{group_name}/{filename}/rename")
async def rename_route_in_group(group_name: str, filename: str, req: RouteRenameReq, _: bool = Depends(check_admin)):
    success, message = route_group_service.rename_route_file(group_name, filename, req.new_name)
    return json_success() if success else json_error(message)


@router.delete("/api/route_groups/{group_name}/{filename}")
async def delete_route_in_group(group_name: str, filename: str, _: bool = Depends(check_admin)):
    success, message = route_group_service.delete_route_file(group_name, filename)
    return json_success() if success else json_error(message)


@router.delete("/api/route_groups/{group_name}")
async def delete_route_group_entire(group_name: str, _: bool = Depends(check_admin)):
    success, message = route_group_service.delete_route_group(group_name)
    return json_success() if success else json_error(message)
