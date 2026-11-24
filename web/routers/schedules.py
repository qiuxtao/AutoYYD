import asyncio
import json
import re
from dataclasses import asdict
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from sqlalchemy.orm import Session

from core.task_periods import TaskPeriod, parse_task_periods, period_counts, qualified_minute_counts
from core.yun import MORNING_TARGET_RUNS, MORNING_WINDOW, NIGHT_TARGET_RUNS, NIGHT_WINDOW, YunCore
from web import models
from web.database import get_db
from web.dependencies import check_admin

router = APIRouter()

_PRESET_PERIODS = {
    "morning": ("晨跑", MORNING_WINDOW, MORNING_TARGET_RUNS),
    "night": ("夜跑", NIGHT_WINDOW, NIGHT_TARGET_RUNS),
}


def _editable_legacy_periods(schedule, resolved_period):
    if schedule.custom_periods:
        return None

    trigger = schedule.target_time
    target_count = max(0, schedule.target_run_count or 0)
    preset = _PRESET_PERIODS.get(resolved_period)
    if preset:
        name, (start, end), default_target = preset
        target = min(target_count, default_target) if target_count else default_target
        period = TaskPeriod(name, start, end, trigger, target)
        if period.contains(trigger):
            return [asdict(period)]

    all_day = TaskPeriod("全天", "00:00", "23:59", trigger, target_count)
    return [asdict(all_day)] if all_day.contains(trigger) else None


def _schedule_period_settings(custom_periods, target_time, run_period, target_run_count):
    try:
        decoded_periods = json.loads(custom_periods) if custom_periods and custom_periods.strip() else None
    except ValueError as exc:
        raise HTTPException(422, detail="自定义时段数据格式无效。") from exc
    try:
        periods = parse_task_periods(decoded_periods)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc

    if periods:
        return min(period.trigger_time for period in periods), "any", 0, periods

    if not target_time or not target_time.strip():
        raise HTTPException(422, detail="请填写定时时间。")
    target_time = target_time.strip()
    if re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", target_time) is None:
        raise HTTPException(422, detail="定时时间必须使用 HH:MM 格式。")
    clean_period = (run_period or "any").strip().lower()
    if clean_period not in ("auto", "morning", "night", "any"):
        clean_period = "any"
    return target_time, clean_period, target_run_count, periods


@router.post("/schedules/add")
async def add_schedule(
    request: Request,
    group_name: str = Form("未命名任务组"),
    target_time: str | None = Form(None),
    route_type: str = Form(...),
    random_delay_minutes: int = Form(0),
    target_run_count: int = Form(0),
    run_period: str = Form("any"),
    custom_periods: str | None = Form(None),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    target_time, clean_period, target_run_count, periods = _schedule_period_settings(
        custom_periods, target_time, run_period, target_run_count,
    )
    stored_periods = [asdict(period) for period in periods] if periods else None
    form_data = await request.form()
    user_ids = form_data.getlist("user_ids")
    run_days_list = form_data.getlist("run_days")
    run_days_str = ",".join(run_days_list) if run_days_list else "1,2,3,4,5,6,7"
    group_id = str(uuid4())[:8]
    
    for uid_str in user_ids:
        sched = models.Schedule(
            user_id=int(uid_str),
            group_id=group_id,
            group_name=group_name,
            target_time=target_time,
            route_type=route_type,
            run_days=run_days_str,
            random_delay_minutes=random_delay_minutes,
            target_run_count=target_run_count,
            run_period=clean_period,
            custom_periods=stored_periods,
            last_run_status="Pending",
            is_active=True
        )
        db.add(sched)
    db.commit()
    return RedirectResponse(url="/", status_code=303)

@router.post("/schedules/edit")
async def edit_schedule_group(
    request: Request,
    group_id: str = Form(...),
    group_name: str = Form("未命名任务组"),
    target_time: str | None = Form(None),
    route_type: str = Form(...),
    random_delay_minutes: int = Form(0),
    target_run_count: int = Form(0),
    run_period: str = Form("any"),
    custom_periods: str | None = Form(None),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    target_time, clean_period, target_run_count, periods = _schedule_period_settings(
        custom_periods, target_time, run_period, target_run_count,
    )
    stored_periods = [asdict(period) for period in periods] if periods else None
    form_data = await request.form()
    new_user_ids = set([int(uid) for uid in form_data.getlist("user_ids")])
    run_days_list = form_data.getlist("run_days")
    run_days_str = ",".join(run_days_list) if run_days_list else "1,2,3,4,5,6,7"
    
    existing_scheds = db.query(models.Schedule).filter(models.Schedule.group_id == group_id).all()
    existing_user_ids = set([s.user_id for s in existing_scheds])
    
    for s in existing_scheds:
        if s.user_id not in new_user_ids:
            db.delete(s)
        else:
            period_settings_changed = s.custom_periods != stored_periods
            s.group_name = group_name
            s.target_time = target_time
            s.route_type = route_type
            s.run_days = run_days_str
            s.random_delay_minutes = random_delay_minutes
            s.target_run_count = target_run_count
            s.run_period = clean_period
            s.custom_periods = stored_periods
            if s.last_run_status == "已达标" and periods and period_settings_changed:
                minute_counts = s.user.term_qualified_minutes if s.user else None
                if minute_counts is None or any(
                    period.target == 0 or count < period.target
                    for period, count in zip(periods, period_counts(periods, minute_counts))
                ):
                    s.is_active = True
                    s.last_run_status = "Pending"
            elif s.last_run_status == "已达标" and not periods:
                resolved_period = YunCore.resolve_schedule_period(target_time, clean_period)
                if resolved_period == "morning":
                    current_period_runs = (getattr(s.user, "current_morning_runs", 0) or 0) if s.user else 0
                elif resolved_period == "night":
                    current_period_runs = (getattr(s.user, "current_night_runs", 0) or 0) if s.user else 0
                else:
                    current_period_runs = (getattr(s.user, "current_qualified_runs", 0) or 0) if s.user else 0
                if target_run_count == 0 or target_run_count > current_period_runs:
                    s.is_active = True
                    s.last_run_status = "Pending"
            
    for uid in new_user_ids - existing_user_ids:
        new_sched = models.Schedule(
            user_id=uid,
            group_id=group_id,
            group_name=group_name,
            target_time=target_time,
            route_type=route_type,
            run_days=run_days_str,
            random_delay_minutes=random_delay_minutes,
            target_run_count=target_run_count,
            run_period=clean_period,
            custom_periods=stored_periods,
            last_run_status="Pending",
            is_active=True
        )
        db.add(new_sched)
        
    db.commit()
    return RedirectResponse(url="/", status_code=303)

@router.get("/api/schedules/{schedule_id}/logs")
async def get_schedule_logs(
    schedule_id: int,
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    from jobs.tasks import ACTIVE_RUNNING_TASKS
    is_running = schedule_id in ACTIVE_RUNNING_TASKS
    current_run = None
    if is_running:
        st = ACTIVE_RUNNING_TASKS[schedule_id]
        current_run = {
            "start_time": st.get("start_time", ""),
            "username": st.get("username", ""),
            "steps": list(st.get("steps", []))
        }

    s = db.query(models.Schedule).filter(models.Schedule.id == schedule_id).first()
    if not s:
        return JSONResponse({"success": False, "message": "计划不存在"}, status_code=404)

    logs = db.query(models.RunLog).filter(
        (models.RunLog.schedule_id == schedule_id) | (models.RunLog.user_id == s.user_id)
    ).order_by(models.RunLog.id.desc()).limit(30).all()

    history = []
    for l in logs:
        steps = []
        if l.step_logs:
            try:
                steps = json.loads(l.step_logs)
            except Exception:
                steps = []
        history.append({
            "id": l.id,
            "schedule_id": l.schedule_id or schedule_id,
            "run_time": l.run_time.strftime("%Y-%m-%d %H:%M:%S") if l.run_time else "",
            "status": l.status,
            "message": l.message,
            "mileage": l.mileage,
            "duration": l.duration,
            "route_name": l.route_name,
            "steps": steps,
            "step_logs": steps
        })

    res_data = {
        "schedule_id": schedule_id,
        "username": s.user.username if s.user else "",
        "is_running": is_running,
        "current_run": current_run,
        "history": history
    }

    return JSONResponse({
        "success": True,
        "code": 200,
        "data": res_data,
        "schedule_id": schedule_id,
        "username": s.user.username if s.user else "",
        "is_running": is_running,
        "current_run": current_run,
        "history": history
    })

@router.get("/api/runs/execute_stream")
async def execute_schedule_stream(
    schedule_id: int,
    auto_start: bool = False,
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    """
    通过 Server-Sent Events (SSE) 实时执行或接入指定调度计划并向前端流式传输执行日志。
    只有显式指定 auto_start=True 时，才会在任务未运行时主动启动；
    默认为只读监听，任务未运行时直接推送结束包并关闭连接，防止 EventSource 重连产生启动死循环。
    """
    from jobs.tasks import ACTIVE_RUNNING_TASKS, run_job_for_user

    s = db.query(models.Schedule).filter(models.Schedule.id == schedule_id).first()
    if not s:
        async def err_gen():
            yield f"data: {json.dumps({'time': '', 'level': 'ERROR', 'msg': '计划任务不存在', 'done': True})}\n\n"
        return StreamingResponse(err_gen(), media_type="text/event-stream")

    user_id = s.user_id
    sched_id = s.id

    async def log_stream_generator():
        queue = asyncio.Queue()
        sent_step_ids = set()

        if sched_id in ACTIVE_RUNNING_TASKS:
            task_state = ACTIVE_RUNNING_TASKS[sched_id]
            # 先回放已有步骤快照并记录已发送 ID
            existing_steps = list(task_state.get("steps", []))
            for step in existing_steps:
                s_id = step.get("id")
                if s_id is not None:
                    sent_step_ids.add(s_id)
                yield f"data: {json.dumps(step)}\n\n"
            task_state.setdefault("subscribers", []).append(queue)
        else:
            if not auto_start:
                # 默认只读监听：若当前不在运行，直接推送完成信号，防止前端 EventSource 重连自动触发执行
                yield f"data: {json.dumps({'time': '', 'level': 'INFO', 'msg': '打卡任务未在运行或已结束', 'done': True})}\n\n"
                return

            async def run_task_wrapper():
                try:
                    await run_job_for_user(user_id, sched_id)
                except Exception as e:
                    await queue.put({"time": "", "level": "ERROR", "msg": f"任务中途抛出异常: {e}", "done": False})
                finally:
                    await queue.put({"done": True})

            asyncio.create_task(run_task_wrapper())
            await asyncio.sleep(0.05)
            if sched_id in ACTIVE_RUNNING_TASKS:
                task_state = ACTIVE_RUNNING_TASKS[sched_id]
                existing_steps = list(task_state.get("steps", []))
                for step in existing_steps:
                    s_id = step.get("id")
                    if s_id is not None and s_id not in sent_step_ids:
                        sent_step_ids.add(s_id)
                        yield f"data: {json.dumps(step)}\n\n"
                task_state.setdefault("subscribers", []).append(queue)

        last_sent_msg = ""
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=25.0)
                    if item.get("done") and not item.get("msg"):
                        if "执行流程已结束" not in last_sent_msg:
                            yield f"data: {json.dumps({'time': '', 'level': 'INFO', 'msg': '执行流程已结束', 'done': True})}\n\n"
                        else:
                            yield f"data: {json.dumps({'done': True})}\n\n"
                        break

                    s_id = item.get("id")
                    if s_id is not None and s_id in sent_step_ids:
                        continue
                    if s_id is not None:
                        sent_step_ids.add(s_id)

                    last_sent_msg = item.get("msg", "")
                    yield f"data: {json.dumps(item)}\n\n"
                    if item.get("done"):
                        break
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            if sched_id in ACTIVE_RUNNING_TASKS and queue in ACTIVE_RUNNING_TASKS[sched_id].get("subscribers", []):
                ACTIVE_RUNNING_TASKS[sched_id]["subscribers"].remove(queue)

    return StreamingResponse(
        log_stream_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )

@router.post("/runs/manual_trigger")
async def manual_trigger_single(
    schedule_id: int = Form(...),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    from jobs.tasks import scheduler, run_job_for_user
    s = db.query(models.Schedule).filter(models.Schedule.id == schedule_id).first()
    if s:
        scheduler.add_job(
            run_job_for_user,
            args=[s.user_id, s.id],
            misfire_grace_time=300
        )
    return RedirectResponse(url="/", status_code=303)

@router.post("/schedules/run")
async def run_schedule(
    user_id: int = Form(...),
    group_id: str = Form(""),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    from jobs.tasks import run_job_for_user
    import threading
    t = threading.Thread(target=run_job_for_user, args=(user_id, group_id))
    t.start()
    return RedirectResponse(url="/", status_code=303)

@router.post("/schedules/delete_group")
async def delete_schedule_group(group_id: str = Form(...), db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    scheds = db.query(models.Schedule).filter(models.Schedule.group_id == group_id).all()
    for s in scheds:
        db.delete(s)
    db.commit()
    return RedirectResponse(url="/", status_code=303)

@router.post("/api/schedules/{schedule_id}/toggle_active")
async def toggle_schedule_active(schedule_id: int, db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    from fastapi.responses import JSONResponse
    sched = db.query(models.Schedule).filter(models.Schedule.id == schedule_id).first()
    if sched:
        sched.is_active = not sched.is_active
        db.commit()
        return JSONResponse({"success": True, "new_state": sched.is_active})
    return JSONResponse({"success": False, "message": "Task not found"})

@router.post("/api/runs/stop")
async def stop_schedule_run(
    schedule_id: int = Form(...),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    """一键停止正在运行的跑步任务"""
    from jobs.tasks import stop_job_by_schedule_id, ACTIVE_RUNNING_TASKS
    from fastapi.responses import JSONResponse
    
    stopped = stop_job_by_schedule_id(schedule_id)
    
    # 同步检查修正数据库中的状态
    s = db.query(models.Schedule).filter(models.Schedule.id == schedule_id).first()
    if s and s.last_run_status in ["Running", "运行中"]:
        s.last_run_status = "失败"
        db.commit()

    if stopped:
        return JSONResponse({"success": True, "message": "已向打卡任务发送终止指令，任务正在停止"})
    else:
        return JSONResponse({"success": True, "message": "该打卡任务当前已处于停止状态"})

@router.get("/api/schedules")
async def get_schedules_json(db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    """获取所有定时任务的 JSON 列表"""
    from jobs.daily_quota import account_key, business_now, confirmed_counts_for_day, daily_limits_by_account
    from jobs.tasks import ACTIVE_RUNNING_TASKS, automatic_waiting_status

    try:
        schedules = db.query(models.Schedule).all()
        business_date = business_now().date()
        daily_counts = confirmed_counts_for_day(db, business_date)
        daily_limits = daily_limits_by_account(db)
        active_automatic_owners = {
            state.get("automatic_owner") for state in ACTIVE_RUNNING_TASKS.values()
        }
        daily_rows = db.query(
            models.DailyAutoRun.school_id,
            models.DailyAutoRun.yun_username,
            models.DailyAutoRun.state,
            models.DailyAutoRun.owner_token,
        ).filter(
            models.DailyAutoRun.business_date == business_date,
            models.DailyAutoRun.state.in_(("running", "pending")),
        )
        daily_statuses = {}
        for school_id, yun_username, state, owner_token in daily_rows:
            if state == "running" and (not owner_token or owner_token not in active_automatic_owners):
                state = "pending"
            daily_statuses[(school_id, yun_username)] = state

        results = []
        for s in schedules:
            user = s.user
            is_running = s.id in ACTIVE_RUNNING_TASKS
            last_status = "运行中" if is_running else s.last_run_status
            account = account_key(user) if user else None
            daily_limit = daily_limits.get(account, 0)
            qualified_today = daily_counts.get(account, 0)
            if daily_limit > 0 and qualified_today >= daily_limit:
                auto_status = "qualified"
            else:
                hold_status = daily_statuses.get(account) if daily_limit > 0 else None
                auto_status = hold_status or automatic_waiting_status(s.id, business_date)
            raw_period = getattr(s, 'run_period', 'auto') or 'auto'
            resolved_period = YunCore.resolve_schedule_period(s.target_time, raw_period)
            minute_counts = user.term_qualified_minutes if user else None
            custom_progress = (
                period_counts(parse_task_periods(s.custom_periods), minute_counts)
                if s.custom_periods and minute_counts is not None else None
            )
            results.append({
                "id": s.id,
                "user_id": s.user_id,
                "username": s.user.username if s.user else "Unknown",
                "target_time": s.target_time,
                "route_type": s.route_type,
                "random_delay_minutes": s.random_delay_minutes,
                "target_run_count": getattr(s, 'target_run_count', 0),
                "run_period": resolved_period,
                "raw_run_period": raw_period,
                "custom_periods": s.custom_periods,
                "custom_period_progress": custom_progress,
                "editable_periods": _editable_legacy_periods(s, resolved_period),
                "current_qualified_runs": (getattr(s.user, 'current_qualified_runs', 0) or 0) if s.user else 0,
                "current_morning_runs": (getattr(s.user, 'current_morning_runs', 0) or 0) if s.user else 0,
                "current_night_runs": (getattr(s.user, 'current_night_runs', 0) or 0) if s.user else 0,
                "current_total_runs": (getattr(s.user, 'current_total_runs', 0) or 0) if s.user else 0,
                "current_term_name": getattr(s.user, 'current_term_name', '') if s.user else '',
                "term_sync_status": getattr(s.user, 'term_sync_status', 'success') if s.user else 'success',
                "term_sync_error": getattr(s.user, 'term_sync_error', '') if s.user else '',
                "is_running": is_running,
                "last_run_status": last_status,
                "auto_status": auto_status,
                "daily_run_limit": daily_limit,
                "daily_qualified_count": qualified_today,
                "last_run_time": s.last_run_time.strftime('%Y-%m-%d %H:%M:%S') if s.last_run_time else '-',
                "group_id": s.group_id,
                "group_name": getattr(s, 'group_name', '未命名任务组'),
                "run_days": getattr(s, 'run_days', '1,2,3,4,5,6,7'),
                "is_active": s.is_active,
            })
        return JSONResponse({"success": True, "data": results})
    except Exception as e:
        return JSONResponse({"success": False, "message": f"加载任务数据失败: {e}"})

@router.post("/api/schedules/sync_term_progress")
async def sync_term_progress(db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    """后台批量同步所有有效用户的当前学期跑次进度，并记录失败账户详情"""
    import time
    from datetime import datetime as _dt
    from core.auth import AuthManager
    from core.yun import YunCore

    users = db.query(models.User).all()
    config = models.get_or_create_system_config(db)
    if not config:
        return JSONResponse({"success": False, "message": "系统配置缺失"})

    from core.version import get_latest_app_version
    app_edition = await get_latest_app_version(db=db)
    md5key = config.yun_md5key
    platform_str = config.yun_platform
    school_login_url = config.yun_school_login_url
    public_key = config.yun_public_key
    private_key = config.yun_private_key
    cipherkey = config.yun_cipherkey
    cipherkeyencrypted = config.yun_cipherkey_encrypted

    synced_count = 0
    failed_count = 0
    failed_details = []
    synced_details = []

    async def fetch_for_user(u):
        nonlocal synced_count, failed_count
        err_msg = ""
        try:
            utc = str(int(time.time()))
            auth = AuthManager(u.device_id, u.device_name, u.sys_edition, app_edition, md5key, platform_str, cipherkey, cipherkeyencrypted)
            try:
                lres = await auth.login(u.yun_username, u.yun_password, u.school_id, u.school_host, school_login_url, u.uuid, utc)
            except Exception as e_login:
                err_msg = f"登录异常: {e_login}"
                failed_count += 1
                u.term_sync_status = "failed"
                u.term_sync_error = err_msg
                failed_details.append({"user_id": u.id, "username": u.username, "reason": err_msg})
                return

            if not lres or not lres.get("token"):
                err_msg = "登录失败: 未能获取到会话 Token (可能是账号或密码错误)"
                failed_count += 1
                u.term_sync_status = "failed"
                u.term_sync_error = err_msg
                failed_details.append({"user_id": u.id, "username": u.username, "reason": err_msg})
                return

            token = lres["token"]
            u.yun_token = token
            core = YunCore(token, u.device_id, u.device_name, u.uuid, "", utc,
                           u.school_host, u.school_id, app_edition, md5key, platform_str,
                           public_key, private_key, cipherkey, cipherkeyencrypted, {})
            try:
                s, terms = await core.get_terms()
            except Exception as e_terms:
                err_msg = f"获取学期列表超时或异常: {e_terms}"
                failed_count += 1
                u.term_sync_status = "failed"
                u.term_sync_error = err_msg
                failed_details.append({"user_id": u.id, "username": u.username, "reason": err_msg})
                return

            if s and terms:
                curr_term_obj = YunCore.get_current_term_info(terms)
                curr_term = curr_term_obj['value']
                try:
                    s2, data = await core.get_term_history(curr_term)
                except Exception as e_hist:
                    err_msg = f"获取历史跑次超时或异常: {e_hist}"
                    failed_count += 1
                    u.term_sync_status = "failed"
                    u.term_sync_error = err_msg
                    failed_details.append({"user_id": u.id, "username": u.username, "reason": err_msg})
                    return

                if s2 and isinstance(data, list):
                    summary = YunCore.summarize_term_runs(data)
                    qualified = summary["effective_qualified"]
                    morning_q = summary["morning_qualified"]
                    night_q = summary["night_qualified"]
                    u.current_qualified_runs = qualified
                    u.current_morning_runs = morning_q
                    u.current_night_runs = night_q
                    u.current_total_runs = summary["total_runs"]
                    u.term_qualified_minutes = qualified_minute_counts(data)
                    u.current_term_name = curr_term_obj.get('key', curr_term)
                    u.term_runs_updated_at = _dt.now()
                    u.term_sync_status = "success"
                    u.term_sync_error = ""
                    synced_count += 1
                    synced_details.append({
                        "user_id": u.id,
                        "username": u.username,
                        "qualified": qualified,
                        "morning": morning_q,
                        "night": night_q,
                        "total": summary["total_runs"],
                    })
                    return
                else:
                    err_msg = f"获取记录失败: {data}"
            else:
                err_msg = f"获取学期列表失败: {terms}"

            failed_count += 1
            u.term_sync_status = "failed"
            u.term_sync_error = err_msg
            failed_details.append({"user_id": u.id, "username": u.username, "reason": err_msg})
        except Exception as e_all:
            err_msg = f"网络异常: {e_all}"
            failed_count += 1
            u.term_sync_status = "failed"
            u.term_sync_error = err_msg
            failed_details.append({"user_id": u.id, "username": u.username, "reason": err_msg})

    # 控制并发量为 5，避免造成风控压力
    semaphore = asyncio.Semaphore(5)
    async def sem_fetch(u):
        async with semaphore:
            await fetch_for_user(u)

    tasks = [sem_fetch(u) for u in users]
    if tasks:
        await asyncio.gather(*tasks)
    db.commit()

    return JSONResponse({
        "success": True, 
        "message": f"学期进度同步完成：成功 {synced_count} 个，失败 {failed_count} 个",
        "synced_count": synced_count,
        "failed_count": failed_count,
        "failed_details": failed_details,
        "synced_details": synced_details
    })
