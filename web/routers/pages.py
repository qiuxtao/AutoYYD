from collections import Counter

from fastapi import APIRouter, Request, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
import configparser
import os

from web.database import get_db
from web import models
from web.dependencies import check_admin
from core.cloud_accounts import cloud_account_key
from core.security import create_access_token

router = APIRouter()
templates = Jinja2Templates(directory="web/templates")

@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request, "error": ""})

@router.post("/login")
async def do_login(request: Request, username: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    config = models.get_or_create_system_config(db)
    
    admin_u = config.web_admin_username if config else "admin"
    admin_p = config.web_admin_password if config else "admin"
    
    if username == admin_u and password == admin_p:
        session_token = create_access_token({"sub": "admin"})
        res = RedirectResponse(url="/", status_code=303)
        res.set_cookie(key="admin_session", value=session_token, httponly=True)
        return res
    else:
        return templates.TemplateResponse("login.html", {"request": request, "error": "用户名或密码错误。"})

@router.get("/logout")
async def logout(request: Request):
    res = RedirectResponse(url="/login", status_code=303)
    res.delete_cookie("admin_session")
    return res

import time as _time
_APP_VER = str(int(_time.time()))

@router.get("/", response_class=HTMLResponse)
async def read_dashboard(request: Request, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    users = db.query(models.User).all()
    account_keys = {user.id: cloud_account_key(user.school_id, user.yun_username) for user in users}
    binding_counts = Counter(key for key in account_keys.values() if all(key))
    schedules = db.query(models.Schedule).all()
    logs = db.query(models.RunLog).order_by(models.RunLog.id.desc()).limit(20).all()
    push_groups = db.query(models.PushGroup).all()
    config = models.get_or_create_system_config(db)
    return templates.TemplateResponse("dashboard.html", {
        "request": request, 
        "users": users,
        "duplicate_cloud_user_ids": {user_id for user_id, key in account_keys.items() if binding_counts[key] > 1},
        "schedules": schedules,
        "logs": logs,
        "push_groups": push_groups,
        "config": config,
        "app_ver": _APP_VER
    })

@router.get("/settings", response_class=HTMLResponse)
async def read_settings(request: Request, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    return RedirectResponse(url="/?tab=settings", status_code=303)
