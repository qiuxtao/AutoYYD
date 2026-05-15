from fastapi import APIRouter

from web.routers import (
    logs,
    push_groups,
    route_groups,
    schedules,
    schools,
    settings,
    users,
    yun_history,
)

router = APIRouter()

for module in (
    schools,
    users,
    schedules,
    push_groups,
    yun_history,
    route_groups,
    logs,
    settings,
):
    router.include_router(module.router)
