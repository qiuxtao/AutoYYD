import asyncio
import logging

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from jobs.tasks import init_scheduler
from notifications.qq_bot import manager
from web.database import init_db
from web.dependencies import NotAuthenticatedException
from web.logging_config import configure_logging
from web.middleware import real_ip_middleware
from web.routers import api, onebot_ws, pages, faces


configure_logging()

app = FastAPI(title="云运动 Web 控制台")
app.mount("/static", StaticFiles(directory="web/static"), name="static")
app.middleware("http")(real_ip_middleware)


@app.exception_handler(NotAuthenticatedException)
async def auth_exception_handler(request: Request, exc: NotAuthenticatedException):
    return RedirectResponse(url="/login")


@app.on_event("startup")
def on_startup():
    init_db()
    uvicorn_logger = logging.getLogger("uvicorn")
    uvicorn_logger.info("Database initialized.")
    init_scheduler()
    uvicorn_logger.info("APScheduler started.")
    try:
        manager.set_loop(asyncio.get_running_loop())
    except RuntimeError:
        pass


app.include_router(pages.router)
app.include_router(api.router)
app.include_router(onebot_ws.router)
app.include_router(faces.router)

