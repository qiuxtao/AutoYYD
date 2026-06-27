from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from web import models
from web.database import get_db
from web.dependencies import check_admin

router = APIRouter()

@router.post("/schedules/add")
async def add_schedule(
    request: Request,
    group_name: str = Form("未命名任务组"),
    target_time: str = Form(...),
    route_type: str = Form(...),
    random_delay_minutes: int = Form(0),
    target_run_count: int = Form(0),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    form_data = await request.form()
    user_ids = form_data.getlist("user_ids")
    run_days_list = form_data.getlist("run_days")
    run_days_str = ",".join(run_days_list) if run_days_list else "1,2,3,4,5,6,7"
    import uuid
    group_id = str(uuid.uuid4())[:8]
    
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
    target_time: str = Form(...),
    route_type: str = Form(...),
    random_delay_minutes: int = Form(0),
    target_run_count: int = Form(0),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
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
            s.group_name = group_name
            s.target_time = target_time
            s.route_type = route_type
            s.run_days = run_days_str
            s.random_delay_minutes = random_delay_minutes
            s.target_run_count = target_run_count
            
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
            last_run_status="Pending",
            is_active=True
        )
        db.add(new_sched)
        
    db.commit()
    return RedirectResponse(url="/", status_code=303)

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

@router.get("/api/schedules")
async def get_schedules_json(db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    """获取所有定时任务的 JSON 列表"""
    from fastapi.responses import JSONResponse
    try:
        schedules = db.query(models.Schedule).all()
        results = []
        for s in schedules:
            results.append({
                "id": s.id,
                "user_id": s.user_id,
                "username": s.user.username if s.user else "Unknown",
                "target_time": s.target_time,
                "route_type": s.route_type,
                "random_delay_minutes": s.random_delay_minutes,
                "target_run_count": getattr(s, 'target_run_count', 0),
                "last_run_status": s.last_run_status,
                "last_run_time": s.last_run_time.strftime('%Y-%m-%d %H:%M:%S') if s.last_run_time else '-',
                "group_id": s.group_id,
                "group_name": getattr(s, 'group_name', '未命名任务组'),
                "run_days": getattr(s, 'run_days', '1,2,3,4,5,6,7'),
                "is_active": s.is_active,
                "user_is_active": s.user.is_active if s.user else False
            })
        return JSONResponse({"success": True, "data": results})
    except Exception as e:
        return JSONResponse({"success": False, "message": f"加载任务数据失败: {e}"})
