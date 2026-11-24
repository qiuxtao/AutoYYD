from apscheduler.schedulers.asyncio import AsyncIOScheduler
import pytz
import datetime
import os
import json
import random
import time
import asyncio
from apscheduler.jobstores.base import ConflictingIdError
from loguru import logger
from sqlalchemy.orm import Session
import configparser

from web.database import SessionLocal
from web import models
from web.models import Schedule, User, RunLog, SystemConfig, UserFace, get_or_create_system_config
from core.auth import AuthManager
from core.task_periods import TaskPeriod, parse_task_periods, period_counts, qualified_minute_counts
from core.yun import BEIJING_TIMEZONE, YunCore
from jobs.automatic_schedules import (
    AutomaticStart,
    account_schedules,
    reconcile_automatic_day,
    schedule_needs_history,
    schedule_slot_at,
    select_automatic_schedule,
)
from jobs.daily_quota import (
    account_daily_limit, account_key, business_now, claim_day, confirmed_count, daily_limits_by_account, get_day,
    mark_pending, release_day, store_record_id,
)
from notifications.qq_bot import notify_run_success as qq_notify_success, notify_run_failed as qq_notify_failed
from notifications.tg_bot import notify_run_success as tg_notify_success, notify_run_failed as tg_notify_failed

def _dispatch_notify_success(chat_id, notify_type, username, mileage, duration, stats_msg, face_info=None):
    if notify_type == "tgbot":
        tg_notify_success(chat_id, notify_type, username, mileage, duration, stats_msg, face_info=face_info)
    else:
        qq_notify_success(chat_id, notify_type, username, mileage, duration, stats_msg, face_info=face_info)

def _dispatch_notify_failed(chat_id, notify_type, username, error_msg, face_info=None):
    if notify_type == "tgbot":
        tg_notify_failed(chat_id, notify_type, username, error_msg, face_info=face_info)
    else:
        qq_notify_failed(chat_id, notify_type, username, error_msg, face_info=face_info)

scheduler = AsyncIOScheduler(timezone=pytz.timezone('Asia/Shanghai'))

# 全局正在执行的任务运行态: schedule_id -> dict
ACTIVE_RUNNING_TASKS = {}
_AUTOMATIC_SCHEDULE_STATUSES = {}


def automatic_waiting_status(schedule_id: int, business_date: datetime.date) -> str | None:
    day, state, expires = _AUTOMATIC_SCHEDULE_STATUSES.get(schedule_id, (None, None, None))
    return state if day == business_date and (expires is None or business_now() < expires) else None


def _set_automatic_status(schedule_id, day, state, expires=None):
    if state:
        _AUTOMATIC_SCHEDULE_STATUSES[schedule_id] = (day, state, expires)
    elif _AUTOMATIC_SCHEDULE_STATUSES.get(schedule_id, (None,))[0] == day:
        _AUTOMATIC_SCHEDULE_STATUSES.pop(schedule_id, None)


def _active_automatic_owners():
    return {state["automatic_owner"] for state in ACTIVE_RUNNING_TASKS.values() if state.get("automatic_owner")}


async def _check_automatic_day(core, automatic, limit):
    day = automatic.slot.date()
    if limit:
        with SessionLocal() as db:
            if confirmed_count(db, automatic.account, day) >= limit:
                return "qualified", None
            claimed = get_day(db, automatic.account, day)
            if claimed and claimed.owner_token in _active_automatic_owners():
                return "running", None

    success, records = await core.get_automatic_run_history(day)
    if not success or not isinstance(records, list):
        return "pending", None
    state = "clear"
    if limit:
        with SessionLocal() as db:
            state = reconcile_automatic_day(db, automatic.account, day, records, _active_automatic_owners(), limit=limit)
    return state, records


async def _login_run_user(user, config, app_edition, utc):
    auth = AuthManager(
        user.device_id, user.device_name, user.sys_edition, app_edition,
        config.yun_md5key, config.yun_platform, config.yun_cipherkey, config.yun_cipherkey_encrypted,
    )
    login = await auth.login(
        user.yun_username, user.yun_password, user.school_id, user.school_host,
        config.yun_school_login_url, user.uuid, utc,
    )
    return login['token']

def stop_job_by_schedule_id(schedule_id: int) -> bool:
    """终止指定 schedule_id 正在运行的打卡任务"""
    if schedule_id in ACTIVE_RUNNING_TASKS:
        task_state = ACTIVE_RUNNING_TASKS[schedule_id]
        task_state["is_cancelled"] = True
        stop_event = task_state.get("stop_event")
        if stop_event:
            stop_event.set()
        return True
    return False


def clamp_delay_for_period(
    now_dt: datetime.datetime,
    run_period: str,
    delay_minutes: int,
    est_run_minutes: int = 16,
    *,
    custom_period: TaskPeriod | None = None,
) -> int:
    """将随机延迟上限裁剪到学校规定跑步时间窗的安全起跑范围内，防止超时无效。

    - 晨跑窗 06:30—07:50：最晚安全起跑 = 07:50 - est_run_minutes
    - 夜跑窗 19:00—20:30：最晚安全起跑 = 20:30 - est_run_minutes
    """
    requested_max = max(0, int(delay_minutes or 0) * 60)
    if requested_max <= 0:
        return 0

    period = (run_period or "any").strip().lower()
    if custom_period and custom_period.covers_full_day:
        return requested_max
    if custom_period:
        window_end = custom_period.closing_at(now_dt)
    elif period == "morning":
        window_end = now_dt.replace(hour=7, minute=50, second=0, microsecond=0)
    elif period == "night":
        window_end = now_dt.replace(hour=20, minute=30, second=0, microsecond=0)
    else:
        return requested_max

    latest_safe_start = window_end - datetime.timedelta(minutes=max(0, int(est_run_minutes)))
    if now_dt >= latest_safe_start:
        return 0
    max_safe_seconds = int((latest_safe_start - now_dt).total_seconds())
    return min(requested_max, max(0, max_safe_seconds))


def start_photo_scene(record_start_time, requested_at: datetime.datetime) -> str:
    """按云端起跑时间选择照片场景，缺少钟点时使用发起请求的时间。"""
    started_at = requested_at
    if isinstance(record_start_time, str) and len(record_start_time.strip()) > 10:
        try:
            started_at = datetime.datetime.fromisoformat(record_start_time.strip())
        except ValueError:
            pass
    if started_at.tzinfo is not None:
        started_at = started_at.astimezone(BEIJING_TIMEZONE)
    return "morning" if 6 <= started_at.hour < 18 else "night"


def select_face_for_scene(face_candidates: list, scene: str):
    pool = [candidate for candidate in face_candidates if candidate.get("scene_type") == scene]

    if not pool:
        return None

    pool.sort(
        key=lambda c: (
            c.get("last_used_at") is not None,
            c.get("last_used_at") or datetime.datetime.min,
            int(c.get("use_count") or 0),
        )
    )
    top_k = pool[:min(3, len(pool))]
    return random.choice(top_k)


def mark_face_used(face_id: int) -> None:
    """记录人脸照片被核验使用一次，更新 LRU 轮换统计。"""
    if not face_id:
        return
    db = SessionLocal()
    try:
        face_obj = db.query(UserFace).filter(UserFace.id == face_id).first()
        if face_obj:
            face_obj.use_count = int(getattr(face_obj, "use_count", 0) or 0) + 1
            face_obj.last_used_at = datetime.datetime.now()
            db.commit()
    except Exception as e:
        logger.warning(f"更新人脸 #{face_id} 使用次数失败: {e}")
        db.rollback()
    finally:
        db.close()


def _period_display_label(period: str) -> str:
    return {
        "morning": "☀️ 晨跑 (06:30-07:50)",
        "night": "🌙 夜跑 (19:00-20:30)",
    }.get(period, "🔄 不限时段")


def add_log(
    user_id: int, 
    status: str, 
    message: str, 
    sched_id: int = None, 
    current_qualified_runs: int = None,
    step_logs: list = None,
    mileage: float = None,
    duration: float = None,
    route_name: str = None,
    effective_period: str = None,
    morning_qualified_runs: int = None,
    night_qualified_runs: int = None,
    term_qualified_minutes: dict[str, int] | None = None,
):
    db = SessionLocal()
    try:
        final_steps = list(step_logs) if step_logs else None
        if final_steps and isinstance(final_steps, list) and len(final_steps) > 0:
            last_msg = final_steps[-1].get("msg", "")
            if "执行流程已结束" not in last_msg:
                final_steps.append({
                    "id": len(final_steps) + 1,
                    "time": datetime.datetime.now().strftime('%H:%M:%S'),
                    "level": "INFO",
                    "msg": "执行流程已结束"
                })
        step_logs_json = json.dumps(final_steps, ensure_ascii=False) if final_steps else None
        log = RunLog(
            user_id=user_id,
            schedule_id=sched_id,
            status=status,
            message=message,
            step_logs=step_logs_json,
            mileage=mileage,
            duration=duration,
            route_name=route_name
        )
        db.add(log)
        if sched_id:
            sched = db.query(Schedule).filter(Schedule.id == sched_id).first()
            if sched:
                sched.last_run_status = status
                sched.last_run_time = datetime.datetime.now()
                target_count = getattr(sched, 'target_run_count', 0) or 0
                if status == "Success" and sched.custom_periods:
                    periods = parse_task_periods(sched.custom_periods)
                    if term_qualified_minutes is not None and periods and all(
                        period.target > 0 and count >= period.target
                        for period, count in zip(periods, period_counts(periods, term_qualified_minutes))
                    ):
                        sched.is_active = False
                        sched.last_run_status = "已达标"
                elif status == "Success" and target_count > 0:
                    sched_period = effective_period or YunCore.resolve_schedule_period(
                        sched.target_time, getattr(sched, 'run_period', 'auto')
                    )
                    if sched_period == "morning" and morning_qualified_runs is not None:
                        period_count = morning_qualified_runs
                    elif sched_period == "night" and night_qualified_runs is not None:
                        period_count = night_qualified_runs
                    else:
                        period_count = current_qualified_runs

                    if period_count is not None and period_count >= target_count:
                        sched.is_active = False
                        sched.last_run_status = "已达标"
                        logger.info(
                            f"计划 #{sched_id} [{_period_display_label(sched_period)}] "
                            f"已达成目标次数 ({period_count}/{target_count}次)，已自动停用。"
                        )
        db.commit()
    except Exception as e:
        logger.error(f"写入打卡日志失败: {e}")
        db.rollback()
    finally:
        db.close()


async def run_job_for_user(user_id: int, schedule_id: int, log_callback=None, *, automatic: AutomaticStart | None = None):
    if schedule_id in ACTIVE_RUNNING_TASKS:
        return
    if automatic:
        _set_automatic_status(schedule_id, automatic.slot.date(), None)
    steps_collected = []
    stop_event = asyncio.Event()
    task_state = {
        "user_id": user_id,
        "username": "",
        "start_time": datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        "steps": steps_collected,
        "subscribers": [],
        "stop_event": stop_event,
        "is_cancelled": False
    }
    ACTIVE_RUNNING_TASKS[schedule_id] = task_state

    async def log_step(msg: str, level: str = "INFO"):
        now_str = datetime.datetime.now().strftime('%H:%M:%S')
        step_id = len(steps_collected) + 1
        entry = {"id": step_id, "time": now_str, "level": level, "msg": msg}
        steps_collected.append(entry)
        for q in list(task_state["subscribers"]):
            try:
                await q.put({"id": step_id, "time": now_str, "level": level, "msg": msg, "done": False})
            except Exception:
                pass
        if log_callback:
            try:
                await log_callback(now_str, level, msg)
            except Exception:
                pass

    try:
        await _run_job(user_id, schedule_id, automatic, task_state, log_step)
    finally:
        owner = task_state.get("automatic_owner")
        if owner:
            try:
                with SessionLocal() as db:
                    mark_pending(db, automatic.account, automatic.slot.date(), owner)
            except Exception as exc:
                logger.error(f"保存自动计划 #{schedule_id} 的待确认状态失败: {exc}")
        for queue in list(task_state["subscribers"]):
            await queue.put({"done": True})
        if ACTIVE_RUNNING_TASKS.get(schedule_id) is task_state:
            ACTIVE_RUNNING_TASKS.pop(schedule_id, None)


async def _run_job(user_id, schedule_id, automatic, task_state, log_step):
    steps_collected = task_state["steps"]
    stop_event = task_state["stop_event"]
    username_val = ""
    db: Session = SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id).first()
        sched = db.query(Schedule).filter(Schedule.id == schedule_id, Schedule.user_id == user_id).first()
        
        if not user or not sched:
            await log_step("指定的账户或计划不存在，无法执行", "ERROR")
            return
        now = business_now()
        custom_periods = parse_task_periods(sched.custom_periods)
        if automatic:
            slot = _open_automatic_slot(sched, user, automatic, now)
            if slot is None:
                return
            custom_period = slot.custom_period
        else:
            custom_period = next((period for period in custom_periods if period.contains(now.strftime("%H:%M"))), None)

        username_val = user.username
        task_state["username"] = username_val

        sched_period = "any" if custom_periods else YunCore.resolve_schedule_period(
            sched.target_time, getattr(sched, "run_period", "auto")
        )
        if custom_period:
            period_tag = f"{custom_period.name} ({custom_period.start}–{custom_period.end})"
        else:
            period_tag = _period_display_label(sched_period)

        # 系统全局日志：仅记录简洁的启动摘要
        logger.info(f"[{user.username}] 启动跑步任务 (计划 #{schedule_id}, 时段: {period_tag}, 模式: {sched.route_type})")
        await log_step(f"开始执行用户 [{user.username}] 的打卡任务 ({period_tag}, 路线类型: {sched.route_type})", "INFO")
        
        config = get_or_create_system_config(db)
        if not config:
            logger.error("SystemConfig not found in database.")
            return

        target_qq = user.qq_number
        target_notify_type = user.qq_notify_type
        if user.push_group_id and user.push_group:
            target_qq = user.push_group.qq_number
            target_notify_type = user.push_group.qq_notify_type
        
        # 提取公共APP参数
        school_host = getattr(user, "school_host", "")
        school_id = getattr(user, "school_id", "")
        
        # 每次执行任务前自动获取并同步最新版本号
        await log_step("正在检查并获取云运动最新版本号...", "INFO")
        from core.version import get_latest_app_version
        app_edition = await get_latest_app_version(db=db, force_refresh=True)
        await log_step(f"当前使用的云运动版本号: {app_edition}", "INFO")

        md5key = config.yun_md5key
        platform = config.yun_platform
        school_name = config.school_name if hasattr(config, "school_name") else ""
        
        public_key = config.yun_public_key
        private_key = config.yun_private_key
        cipherkey = config.yun_cipherkey
        cipherkeyencrypted = config.yun_cipherkey_encrypted
        
        run_config = {
            "strides": config.run_strides,
            "cadence_min_offset": config.run_cadence_min_offset,
            "cadence_max_offset": config.run_cadence_max_offset,
            "enable_coord_drift": config.run_enable_coord_drift,
            "coord_drift_meters": config.run_coord_drift_meters,
            "enable_duration_random": config.run_enable_duration_random,
            "enable_cadence_random": config.run_enable_cadence_random
        }
        split_count = int(config.run_split_count)

        await log_step(f"校验学校业务端点: {school_host} (schoolId: {school_id})", "INFO")
        # Auth check & refresh validation 
        utc = str(int(time.time()))
        
        try:
            await log_step(f"正在进行云运动身份认证 ({user.yun_username})...", "INFO")
            user.yun_token = await _login_run_user(user, config, app_edition, utc)
            db.commit()
            await log_step(f"登录成功，获取会话 Token: {user.yun_token[:8]}****", "SUCCESS")
        except Exception as e:
            error_msg = f"登录失败: {e}"
            logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
            await log_step(error_msg, "ERROR")
            add_log(user.id, "Failed", error_msg, sched.id, step_logs=steps_collected)
            if target_qq:
                _dispatch_notify_failed(target_qq, target_notify_type, user.username, error_msg)
            return

        # 提取用户配置且通过质检的人脸照片 (并校验物理文件实际存在，保留适用时段与轮换计数)
        face_records = db.query(UserFace).filter(
            UserFace.user_id == user.id,
            UserFace.is_qualified == True
        ).all()
        project_root_pre = os.path.dirname(os.path.dirname(__file__))
        valid_face_candidates = []
        for f in face_records:
            clean_rel = (f.file_path or "").replace("\\", "/").lstrip("/")
            abs_p = os.path.normpath(os.path.join(project_root_pre, "data", clean_rel))
            if os.path.isfile(abs_p):
                valid_face_candidates.append({
                    "id": f.id,
                    "file_path": clean_rel,
                    "abs_path": abs_p,
                    "scene_type": (f.scene_type or "").strip().lower(),
                    "use_count": int(getattr(f, "use_count", 0) or 0),
                    "last_used_at": getattr(f, "last_used_at", None),
                })
            else:
                logger.warning(f"[{user.username}] 人脸记录 #{f.id} 物理文件不存在: {abs_p}")

        # 缓存关闭 DB 前的所有必要数据，防止 Session 关闭后懒加载报错
        user_id_val = user.id
        run_account = account_key(user)
        sched_id_val = sched.id
        yun_username_val = user.yun_username
        device_id_val = user.device_id
        device_name_val = user.device_name
        uuid_val = user.uuid
        yun_token_val = user.yun_token
        route_type_val = sched.route_type
        user_face_candidates_val = list(valid_face_candidates)
        sched_period_val = sched_period

    except Exception as e:
        error_msg = f"任务准备阶段异常: {e}"
        logger.warning(f"[{username_val or 'User#' + str(user_id)}] 跑步任务初始化失败: {error_msg}")
        await log_step(error_msg, "ERROR")
        add_log(user_id, "Failed", error_msg, schedule_id, step_logs=steps_collected)
        return
    finally:
        db.close()

    # ============ 此时已安全关闭数据库连接，开始长达十几分钟的模拟跑步 ============
    try:
        route_filename = ""
        # 初始化 Yun Core
        core = YunCore(
            yun_token_val, device_id_val, device_name_val, uuid_val, "", utc, 
            school_host, school_id, app_edition, md5key, platform,
            public_key, private_key, cipherkey, cipherkeyencrypted, run_config
        )
        
        await log_step("正在向云运动服务端请求初始化运动参数...", "INFO")
        success, msg = await core.init_run_info(expected_period=sched_period_val)
        if not success:
            error_msg = f"初始化运行参数失败: {msg}"
            logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
            await log_step(error_msg, "ERROR")
            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg)
            return
        await log_step("初始化运动参数成功", "INFO")

        # 先检查账号有照片，具体照片池以云端起跑时间为准。
        run_face_status = getattr(core, "runFaceStatus", "N")
        face_verify_info = "免核验 (学校未开启)" if run_face_status != 'Y' else "要求核验 (等待触发)"
        if run_face_status == 'Y':
            await log_step("⚠️ 学校打卡任务已开启【强制人脸核验】(runFaceStatus=Y)", "WARN")
            if not user_face_candidates_val:
                error_msg = "该学校任务要求人脸核验，但当前账号尚未配置合格人脸照片！已提前中止起跑，请前往【账号管理 -> 人脸管理】上传免冠自拍照。"
                logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
                await log_step(error_msg, "ERROR")
                add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
                if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info="拦截 (未配置合格自拍)")
                return

        else:
            await log_step("学校打卡任务未要求人脸核验 (runFaceStatus=N)", "INFO")

        if automatic:
            await log_step("正在核对账号今日自动调度额度", "INFO")
            if not await _reserve_automatic_start(core, automatic, user_id, schedule_id, task_state):
                await log_step("本次自动计划未获准起跑", "INFO")
                return
        else:
            await log_step("正在向服务器申请创建跑步记录 (start_run)...", "INFO")
        requested_at = business_now()
        owner = task_state.get("automatic_owner")
        expected_scene = start_photo_scene(None, requested_at)
        if run_face_status == 'Y' and not any(c.get("scene_type") == expected_scene for c in user_face_candidates_val):
            if owner:
                with SessionLocal() as db:
                    release_day(db, automatic.account, automatic.slot.date(), owner)
            scene_label = "白天" if expected_scene == "morning" else "夜间"
            error_msg = f"账号没有{scene_label}合格人脸照片，已取消起跑"
            await log_step(error_msg, "ERROR")
            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
            if target_qq:
                _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg)
            return
        success, msg = await core.start_run()
        record_id = YunCore.run_record_id({"id": core.crsRunRecordId}) if owner else None
        if record_id is not None:
            try:
                with SessionLocal() as db:
                    store_record_id(db, automatic.account, automatic.slot.date(), owner, record_id)
            except Exception as exc:
                logger.error(f"保存自动计划 #{schedule_id} 的云端记录 ID 失败: {exc}")
        if not success:
            error_msg = f"创建跑步记录失败: {msg}"
            logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
            await log_step(error_msg, "ERROR")
            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info=face_verify_info)
            return
        if automatic and YunCore.beijing_record_date(core.recordStartTime) != automatic.slot.date():
            error_msg = "云端实际起跑日期与自动计划日期不符或无法确认，已暂停自动任务"
            await log_step(error_msg, "WARN")
            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
            return
        photo_scene = start_photo_scene(core.recordStartTime, requested_at)
        photo_scene_label = "白天" if photo_scene == "morning" else "夜间"
        if run_face_status == 'Y' and not any(c.get("scene_type") == photo_scene for c in user_face_candidates_val):
            error_msg = f"起跑时间对应{photo_scene_label}，账号没有此类合格人脸照片，已结束任务"
            await log_step(error_msg, "ERROR")
            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
            if target_qq:
                _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg)
            return
        start_run_time_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        await log_step(f"开跑记录创建成功: {msg}", "SUCCESS")

        # Load Tasks Map
        path_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "tasks", route_type_val)
        if not os.path.exists(path_dir):
            error_msg = f"找不到打卡路线文件夹: {path_dir}"
            logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
            await log_step(error_msg, "ERROR")
            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info=face_verify_info)
            return

        files = [f for f in os.listdir(path_dir) if f.endswith('.json')]
        if not files:
            error_msg = f"文件夹 {path_dir} 中没有可用路线"
            logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
            await log_step(error_msg, "ERROR")
            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info=face_verify_info)
            return

        route_filename = random.choice(files)
        file = os.path.join(path_dir, route_filename)
        await log_step(f"随机选中路线文件: {route_filename}", "INFO")
        with open(file, 'r', encoding='utf-8') as f:
            task_map = json.loads(f.read())
            
        from randomizer.route_randomizer import add_drift
        enable_coord_drift = run_config.get("enable_coord_drift", True)
        coord_drift_meters = run_config.get("coord_drift_meters", 3.0)
        enable_duration_random = run_config.get("enable_duration_random", True)
        enable_cadence_random = run_config.get("enable_cadence_random", True)
        task_map = add_drift(task_map, enable_coord_drift, enable_duration_random, enable_cadence_random, coord_drift_meters)

        # 人脸核验调度参数配置
        face_triggered = False
        face_trigger_meters = []
        if getattr(core, "runFaceStatus", "N") == 'Y':
            if getattr(core, "randomList", None):
                # 服务端返回的 randomList 为公里，转为米
                face_trigger_meters = [float(km) * 1000.0 for km in core.randomList]
            else:
                # 保底：若服务端未下发 randomList，则以总里程的 60% 为默认触发点
                total_dist_m = float(task_map['data']['recordMileage']) * 1000.0
                face_trigger_meters = [total_dist_m * 0.6]
            km_summary = ", ".join(f"{round(m/1000.0, 3)}km" for m in face_trigger_meters)
            await log_step(f"人脸核验距离窗口已规划: [{km_summary}]", "INFO")

        points = []
        count = 0
        total_points = len(task_map['data']['pointsList'])
        sleep_time = task_map['data']['duration'] / total_points * split_count

        async def _execute_face_verify(is_fallback: bool = False):
            selected_face = select_face_for_scene(user_face_candidates_val, photo_scene)
            if not selected_face:
                raise FileNotFoundError(f"账号没有{photo_scene_label}合格人脸照片")

            abs_face_path = selected_face["abs_path"]
            if not os.path.isfile(abs_face_path):
                raise FileNotFoundError(f"人脸照片物理文件丢失: {selected_face['file_path']}")

            photo_name = os.path.basename(selected_face["file_path"])
            with open(abs_face_path, "rb") as f_img:
                face_bytes = f_img.read()
            import base64
            face_b64 = base64.b64encode(face_bytes).decode("ascii")

            await log_step(
                f"正在向云运动服务器提交人脸核验 (/run/appFace/runFaceInfoComparison, 照片: {photo_name} [{photo_scene_label}])...",
                "INFO"
            )
            f_ok, f_msg, _ = await core.compare_face(face_b64)
            if f_ok:
                mark_face_used(selected_face["id"])
                selected_face["use_count"] = int(selected_face.get("use_count", 0) or 0) + 1
                selected_face["last_used_at"] = datetime.datetime.now()
                suffix = ", 补齐核验" if is_fallback else ""
                verify_info = f"比对通过 (status=Y{suffix}, 照片: {photo_name} [{photo_scene_label}])"
                await log_step(f"[人脸核验] {'补齐' if is_fallback else '服务端'}比对通过 (status=Y)：{f_msg}", "SUCCESS")
                return True, verify_info, ""

            verify_info = f"比对未通过 ({f_msg})"
            err_msg = f"[人脸核验未通过] 服务端反馈: {f_msg}。{'已终止结算！' if is_fallback else '为防被判作弊，打卡已主动终止！'}"
            return False, verify_info, err_msg

        await log_step(f"开始提交打卡轨迹... 共计 {total_points} 个轨迹点 (分批大小: {split_count})", "INFO")
        
        start_t = time.time()
        for idx, point in enumerate(task_map['data']['pointsList']):
            if stop_event.is_set() or task_state.get("is_cancelled"):
                break

            cur_m = float(point.get('runMileage', 0))
            points.append({
                'point': point['point'],
                'runStatus': '1',
                'speed': point['speed'],
                'isFence': 'Y',
                'isMock': False,
                "runMileage": point['runMileage'],
                "runTime": point['runTime'],
                "ts": str(int(time.time()))
            })
            count += 1

            # 监听人脸核验距离窗口
            if getattr(core, "runFaceStatus", "N") == 'Y' and not face_triggered and face_trigger_meters:
                if any(cur_m >= tm for tm in face_trigger_meters):
                    face_triggered = True
                    await log_step(f"[人脸核验] 距离已达 {cur_m/1000.0:.3f}km，命中人脸核验窗口，正在调取合格照片...", "INFO")
                    try:
                        v_ok, face_verify_info, error_msg = await _execute_face_verify(is_fallback=False)
                        if not v_ok:
                            logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
                            await log_step(error_msg, "ERROR")
                            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected, route_name=route_filename)
                            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info=face_verify_info)
                            return
                    except Exception as fe:
                        face_verify_info = f"核验异常 ({fe})"
                        error_msg = f"[人脸核验异常] 执行比对失败: {fe}，流程中止"
                        logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
                        await log_step(error_msg, "ERROR")
                        add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected, route_name=route_filename)
                        if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info=face_verify_info)
                        return

            # 仅向专属执行控制台输出进度打点，不再向全局 system.log 刷屏
            if (idx + 1) % max(1, total_points // 10) == 0 or (idx + 1) == total_points:
                pct = int((idx + 1) / total_points * 100)
                await log_step(f"打卡进度: {pct}% (已提交 {idx+1}/{total_points} 点)", "INFO")
                
            if count == split_count or (idx + 1) == total_points:
                try:
                    await core.split_by_points_map(points, task_map['data']['recodePace'])
                except Exception as e:
                    pass
                if (idx + 1) < total_points:
                    try:
                        # 监听停止事件，若用户在等待期间点击停止，立即唤醒并终止
                        await asyncio.wait_for(stop_event.wait(), timeout=sleep_time)
                        # 被提前唤醒说明已收到停止指令
                        break
                    except asyncio.TimeoutError:
                        pass
                count = 0
                points = []

        if stop_event.is_set() or task_state.get("is_cancelled"):
            cancel_msg = "打卡任务已被用户手动终止"
            logger.warning(f"[{username_val}] 跑步任务结束: 手动终止 (计划 #{sched_id_val})")
            await log_step(cancel_msg, "WARN")
            add_log(user_id_val, "Failed", cancel_msg, sched_id_val, step_logs=steps_collected, route_name=route_filename)
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, cancel_msg, face_info=face_verify_info)
            return

        # 兜底核验：若要求人脸核验但因轨迹点里程跨度未能命中窗口，在结算前必须核验一次
        if getattr(core, "runFaceStatus", "N") == 'Y' and not face_triggered and user_face_candidates_val:
            await log_step("[人脸核验] 轨迹点未完全覆盖预设距离窗口，在结算前执行合规人脸比对...", "INFO")
            try:
                v_ok, face_verify_info, error_msg = await _execute_face_verify(is_fallback=True)
                if not v_ok:
                    logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
                    await log_step(error_msg, "ERROR")
                    add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected, route_name=route_filename)
                    if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info=face_verify_info)
                    return
                face_triggered = True
            except Exception as fe:
                face_verify_info = f"核验异常 ({fe})"
                error_msg = f"[人脸核验异常] 执行比对失败: {fe}，已终止结算"
                await log_step(error_msg, "ERROR")
                add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected, route_name=route_filename)
                if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info=face_verify_info)
                return

        await log_step("所有轨迹点已提交完毕，正在向云运动服务器发送结束与结算信号...", "INFO")
        res = await core.finish_by_points_map(task_map)
        try:
            final_info = json.loads(res)
            if final_info.get("code") == 200:
                end_run_time_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                mileage = float(task_map['data']['recordMileage'])
                duration = float(task_map['data']['duration']) / 60.0
                await log_step(f"跑步结算成功！里程: {mileage:.2f}km, 耗时: {duration:.1f}分钟", "SUCCESS")
                
                # 系统日志只记录最干净的一条成功摘要
                logger.info(f"[{username_val}] 跑步任务结束: 成功 (时段: {period_tag}, 模式: {route_type_val}, 里程: {mileage:.2f}km, 耗时: {duration:.1f}分钟)")
                
                # 获取该用户跑次统计数据（细分晨跑/夜跑与累计合格进度）
                qualified_runs = 0
                morning_runs = None
                night_runs = None
                qualified_minutes = None
                progress_text = ""
                try:
                    t_success, terms = await core.get_terms()
                    if t_success and terms:
                        quota_term = YunCore.find_automatic_term(terms, automatic.slot.date()) if owner else None
                        curr_term_obj = quota_term or YunCore.get_current_term_info(terms)
                        current_term = curr_term_obj['value']
                        if quota_term:
                            h_success, h_data = await core.get_automatic_run_history(automatic.slot.date(), terms=terms)
                        else:
                            h_success, h_data = await core.get_term_history(current_term)
                        if h_success and isinstance(h_data, list):
                            if quota_term:
                                with SessionLocal() as db:
                                    reconcile_automatic_day(
                                        db, automatic.account, automatic.slot.date(), h_data,
                                        _active_automatic_owners() - {owner},
                                        limit=account_daily_limit(db, automatic.account) or 1,
                                    )
                            summary = YunCore.summarize_term_runs(h_data)
                            total_runs = summary["total_runs"]
                            morning_runs = summary["morning_qualified"]
                            night_runs = summary["night_qualified"]
                            qualified_runs = summary["effective_qualified"]
                            qualified_minutes = qualified_minute_counts(h_data)
                            if custom_periods:
                                progress_text = "\n".join(
                                    f"{period.name} 合格 {count}/{period.target} 次" if period.target else
                                    f"{period.name} 合格 {count} 次"
                                    for period, count in zip(custom_periods, period_counts(custom_periods, qualified_minutes))
                                )
                            else:
                                progress_text = (
                                    f"☀️ 晨跑合格 {morning_runs}/{summary['morning_target']} 次\n"
                                    f"🌙 夜跑合格 {night_runs}/{summary['night_target']} 次\n"
                                    f"🎯 有效累计 {qualified_runs}/{summary['total_target']} 次 (总计 {total_runs} 次)"
                                )
                            await log_step("当前学期统计：" + " | ".join(progress_text.splitlines()), "SUCCESS")
                            # 持久化更新用户学期跑次缓存
                            try:
                                with SessionLocal() as db_u:
                                    u_obj = db_u.get(User, user_id_val)
                                    if u_obj and account_key(u_obj) == run_account:
                                        u_obj.current_qualified_runs = qualified_runs
                                        u_obj.current_morning_runs = morning_runs
                                        u_obj.current_night_runs = night_runs
                                        u_obj.current_total_runs = total_runs
                                        u_obj.current_term_name = curr_term_obj.get('key', current_term)
                                        u_obj.term_qualified_minutes = qualified_minutes
                                        u_obj.term_runs_updated_at = datetime.datetime.now()
                                        db_u.commit()
                            except Exception:
                                pass
                except Exception as e:
                    pass

                full_log_msg = f"任务时段: {period_tag}\n选用路线: {route_filename}\n人脸核验: {face_verify_info}\n开始时间: {start_run_time_str}\n结束时间: {end_run_time_str}\n结算数据: {res}"
                stats_msg = "\n".join(filter(None, (
                    f"🕒 任务时段: {period_tag}", f"🗺️ 选用路线: {route_filename}", progress_text,
                    f"📅 开始时间: {start_run_time_str}", f"⏳ 结束时间: {end_run_time_str}", f"📄 结算数据: {res}",
                )))

                await log_step("任务圆满完成！", "SUCCESS")
                add_log(
                    user_id_val, "Success", full_log_msg, sched_id_val, 
                    current_qualified_runs=qualified_runs,
                    step_logs=steps_collected,
                    mileage=mileage,
                    duration=duration,
                    route_name=route_filename,
                    effective_period=sched_period_val,
                    morning_qualified_runs=morning_runs,
                    night_qualified_runs=night_runs,
                    term_qualified_minutes=qualified_minutes,
                )
                if target_qq:
                    _dispatch_notify_success(target_qq, target_notify_type, username_val, mileage, duration, stats_msg, face_info=face_verify_info)
            else:
                raise Exception(res)
        except Exception as e:
            error_msg = str(e)
            await log_step(f"打卡结算失败: {error_msg}", "ERROR")
            logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
            add_log(
                user_id_val, "Failed", error_msg, sched_id_val,
                step_logs=steps_collected,
                route_name=route_filename
            )
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info=face_verify_info if 'face_verify_info' in locals() else None)
    except Exception as e:
        error_msg = f"跑步中途异常: {e}"
        await log_step(error_msg, "ERROR")
        logger.warning(f"[{username_val}] 跑步任务结束: 异常中断 ({error_msg})")
        add_log(
            user_id_val, "Failed", error_msg, sched_id_val,
            step_logs=steps_collected,
            route_name=route_filename if 'route_filename' in locals() else None
        )
        if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info=face_verify_info if 'face_verify_info' in locals() else None)

def _open_automatic_slot(schedule, user, automatic, now):
    if now.date() != automatic.slot.date() or now < automatic.slot or account_key(user) != automatic.account:
        return None
    slot = schedule_slot_at(schedule, automatic.slot)
    return slot if slot and slot.is_open(now) else None


async def _reserve_automatic_start(core, automatic, user_id, schedule_id, task_state):
    day = automatic.slot.date()
    with SessionLocal() as db:
        limit = account_daily_limit(db, automatic.account)
        schedule = db.get(Schedule, schedule_id)
        if schedule is None:
            return False
        needs_history = limit > 0 or schedule_needs_history(schedule, automatic.slot)

    records = []
    if needs_history:
        state, records = await _check_automatic_day(core, automatic, limit)
        if state != "clear":
            _set_automatic_status(schedule_id, day, "pending" if state == "pending" else None)
            return False

    owner = None
    with SessionLocal() as db:
        now = business_now()
        user = db.get(User, user_id)
        schedule = db.get(Schedule, schedule_id)
        if not user or not schedule or schedule.user_id != user_id or task_state["stop_event"].is_set():
            return False
        if _open_automatic_slot(schedule, user, automatic, now) is None:
            return False

        current_limit = account_daily_limit(db, automatic.account)
        if current_limit != limit or (not needs_history and schedule_needs_history(schedule, automatic.slot)):
            return False
        schedules = account_schedules(db, automatic.account) if limit else [schedule]
        selected = select_automatic_schedule(schedules, records, automatic.slot, now)
        if selected is None or selected.schedule.id != schedule_id or selected.time != automatic.slot:
            if selected and selected.time > now:
                _set_automatic_status(schedule_id, day, "waiting", expires=selected.time + datetime.timedelta(minutes=5))
            return False
        if limit:
            owner = claim_day(db, automatic.account, day, schedule_id, limit=limit)

    if owner:
        task_state["automatic_owner"] = owner
        _set_automatic_status(schedule_id, day, None)
    return limit == 0 or owner is not None


async def _automatic_history_client(user_id, account):
    from core.version import get_latest_app_version

    with SessionLocal() as db:
        user = db.get(User, user_id)
        if not user or account_key(user) != account:
            return None
        config = get_or_create_system_config(db)
        app_edition = await get_latest_app_version(db=db)
        utc = str(int(time.time()))
        token = await _login_run_user(user, config, app_edition, utc)
        return YunCore(
            token, user.device_id, user.device_name, user.uuid, "", utc,
            user.school_host, user.school_id, app_edition, config.yun_md5key, config.yun_platform,
            config.yun_public_key, config.yun_private_key, config.yun_cipherkey, config.yun_cipherkey_encrypted, {},
        )


async def evaluate_automatic_schedules(user_id: int, automatic: AutomaticStart):
    day = automatic.slot.date()
    if business_now().date() != day:
        return
    with SessionLocal() as db:
        limit = account_daily_limit(db, automatic.account)
        if limit:
            if confirmed_count(db, automatic.account, day) >= limit:
                return
            claimed = get_day(db, automatic.account, day)
            if claimed and claimed.owner_token in _active_automatic_owners():
                return
        if limit or automatic.schedule_id is None:
            schedules = account_schedules(db, automatic.account)
        else:
            schedule = db.get(Schedule, automatic.schedule_id)
            schedules = [schedule] if schedule and schedule.user_id == user_id else []
    due = [schedule for schedule in schedules if schedule_slot_at(schedule, automatic.slot)]
    if not due:
        return

    state, records = "clear", []
    if limit or any(schedule_needs_history(schedule, automatic.slot) for schedule in schedules):
        try:
            core = await _automatic_history_client(user_id, automatic.account)
            if core is None:
                return
            state, records = await _check_automatic_day(core, automatic, limit)
        except Exception as exc:
            logger.warning(f"检查自动计划 #{due[0].id} 的云端状态失败: {type(exc).__name__}")
            state, records = "pending", None

    now = business_now()
    selected = select_automatic_schedule(schedules, records, automatic.slot, now) if state == "clear" else None
    selected_time = selected.time if selected else None
    for schedule in schedules:
        _set_automatic_status(schedule.id, day, None)
    for schedule in due:
        if state == "pending":
            _set_automatic_status(schedule.id, day, "pending")
        elif selected_time and selected_time > automatic.slot:
            _set_automatic_status(schedule.id, day, "waiting", expires=selected_time + datetime.timedelta(minutes=5))
        else:
            _set_automatic_status(schedule.id, day, None)

    if selected is None or selected.time != automatic.slot:
        return
    schedule = selected.schedule
    max_delay = clamp_delay_for_period(
        selected.time, selected.period, schedule.random_delay_minutes or 0, custom_period=selected.custom_period,
    )
    midnight = selected.time.replace(hour=0, minute=0) + datetime.timedelta(days=1)
    max_delay = min(max_delay, int((midnight - selected.time).total_seconds()) - 1)
    delay = datetime.timedelta(seconds=random.randint(0, max_delay))
    run_at = max(now, selected.time + delay)
    if run_at.date() != day or not selected.is_open(run_at):
        return
    if run_at > now:
        _set_automatic_status(schedule.id, day, "waiting", expires=run_at + datetime.timedelta(minutes=5))
    try:
        scheduler.add_job(
            run_job_for_user, "date", run_date=run_at,
            args=[schedule.user_id, schedule.id], kwargs={"automatic": automatic},
            id=f"auto-run-{schedule.id}-{selected.time.isoformat()}", misfire_grace_time=300,
        )
    except ConflictingIdError:
        pass


def scan_and_run_schedules():
    tick = business_now().replace(second=0, microsecond=0)
    try:
        with SessionLocal() as db:
            matched = db.query(Schedule, User).join(User, Schedule.user_id == User.id).filter(
                Schedule.is_active.is_(True),
                (Schedule.target_time == tick.strftime("%H:%M")) | Schedule.custom_periods.is_not(None),
            ).order_by(Schedule.id).all()
            limits = daily_limits_by_account(db)
            seen_accounts = set()
            for schedule, user in matched:
                account = account_key(user)
                if not all(account) or account in seen_accounts or schedule_slot_at(schedule, tick) is None:
                    continue
                limit = limits.get(account, 0)
                if limit:
                    seen_accounts.add(account)
                automatic = AutomaticStart(account, tick, None if limit else schedule.id)
                try:
                    scheduler.add_job(
                        evaluate_automatic_schedules,
                        args=[schedule.user_id, automatic],
                        id=f"auto-select-{schedule.id}-{tick.isoformat()}", misfire_grace_time=300,
                    )
                except ConflictingIdError:
                    pass
    except Exception as exc:
        logger.error(f"扫描定时计划异常: {exc}")

def init_scheduler():
    scheduler.add_job(scan_and_run_schedules, 'cron', minute='*')
    scheduler.start()
