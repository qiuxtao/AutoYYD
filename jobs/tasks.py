from apscheduler.schedulers.asyncio import AsyncIOScheduler
import pytz
import datetime
import os
import json
import random
import time
import asyncio
from loguru import logger
from sqlalchemy.orm import Session
import configparser

from web.database import SessionLocal
from web.models import Schedule, User, RunLog, SystemConfig, get_or_create_system_config
from core.auth import AuthManager
from core.yun import YunCore
from notifications.qq_bot import notify_run_success as qq_notify_success, notify_run_failed as qq_notify_failed
from notifications.tg_bot import notify_run_success as tg_notify_success, notify_run_failed as tg_notify_failed

def _dispatch_notify_success(chat_id, notify_type, username, mileage, duration, stats_msg):
    if notify_type == "tgbot":
        tg_notify_success(chat_id, notify_type, username, mileage, duration, stats_msg)
    else:
        qq_notify_success(chat_id, notify_type, username, mileage, duration, stats_msg)

def _dispatch_notify_failed(chat_id, notify_type, username, error_msg):
    if notify_type == "tgbot":
        tg_notify_failed(chat_id, notify_type, username, error_msg)
    else:
        qq_notify_failed(chat_id, notify_type, username, error_msg)

scheduler = AsyncIOScheduler(timezone=pytz.timezone('Asia/Shanghai'))

# 全局正在执行的任务运行态: schedule_id -> dict
ACTIVE_RUNNING_TASKS = {}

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


def add_log(
    user_id: int, 
    status: str, 
    message: str, 
    sched_id: int = None, 
    current_qualified_runs: int = None,
    step_logs: list = None,
    mileage: float = None,
    duration: float = None,
    route_name: str = None
):
    db = SessionLocal()
    try:
        step_logs_json = json.dumps(step_logs, ensure_ascii=False) if step_logs else None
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
                if status == "Success" and current_qualified_runs is not None:
                    if getattr(sched, 'target_run_count', 0) > 0 and current_qualified_runs >= sched.target_run_count:
                        sched.is_active = False
                        sched.last_run_status = "已达标"
                        logger.info(f"计划 #{sched_id} 已达成目标次数 ({sched.target_run_count}次)，已自动停用。")
        db.commit()
    except Exception as e:
        logger.error(f"写入打卡日志失败: {e}")
        db.rollback()
    finally:
        db.close()


async def run_job_for_user(user_id: int, schedule_id: int, log_callback=None):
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
        entry = {"time": now_str, "level": level, "msg": msg}
        steps_collected.append(entry)
        for q in list(task_state["subscribers"]):
            try:
                await q.put({"time": now_str, "level": level, "msg": msg, "done": False})
            except Exception:
                pass
        if log_callback:
            try:
                await log_callback(now_str, level, msg)
            except Exception:
                pass

    username_val = ""
    db: Session = SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id).first()
        sched = db.query(Schedule).filter(Schedule.id == schedule_id).first()
        
        if not user or not sched:
            await log_step("指定的账户或计划不存在，无法执行", "ERROR")
            return

        username_val = user.username
        task_state["username"] = username_val
        
        # 系统全局日志：仅记录简洁的启动摘要
        logger.info(f"[{user.username}] 启动跑步任务 (计划 #{schedule_id}, 模式: {sched.route_type})")
        await log_step(f"开始执行用户 [{user.username}] 的打卡任务 (路线类型: {sched.route_type})", "INFO")
        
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
        app_edition = config.yun_app_edition
        md5key = config.yun_md5key
        platform = config.yun_platform
        school_name = config.school_name if hasattr(config, "school_name") else ""
        school_login_url = config.yun_school_login_url
        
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
        auth = AuthManager(user.device_id, user.device_name, user.sys_edition, app_edition, md5key, platform, cipherkey, cipherkeyencrypted)
        utc = str(int(time.time()))
        
        try:
            await log_step(f"正在进行云运动身份认证 ({user.yun_username})...", "INFO")
            login_res = await auth.login(user.yun_username, user.yun_password, school_id, school_host, school_login_url, user.uuid, utc)
            user.yun_token = login_res['token']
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

        # 缓存关闭 DB 前的所有必要数据，防止 Session 关闭后懒加载报错
        user_id_val = user.id
        sched_id_val = sched.id
        yun_username_val = user.yun_username
        device_id_val = user.device_id
        device_name_val = user.device_name
        uuid_val = user.uuid
        yun_token_val = user.yun_token
        route_type_val = sched.route_type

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
        success, msg = await core.init_run_info()
        if not success:
            error_msg = f"初始化运行参数失败: {msg}"
            logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
            await log_step(error_msg, "ERROR")
            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg)
            return
        await log_step("初始化运动参数成功", "INFO")

        await log_step("正在向服务器申请创建跑步记录 (start_run)...", "INFO")
        success, msg = await core.start_run()
        if not success:
            error_msg = f"创建跑步记录失败: {msg}"
            logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
            await log_step(error_msg, "ERROR")
            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg)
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
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg)
            return

        files = [f for f in os.listdir(path_dir) if f.endswith('.json')]
        if not files:
            error_msg = f"文件夹 {path_dir} 中没有可用路线"
            logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
            await log_step(error_msg, "ERROR")
            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg)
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

        points = []
        count = 0
        total_points = len(task_map['data']['pointsList'])
        sleep_time = task_map['data']['duration'] / total_points * split_count

        await log_step(f"开始提交打卡轨迹... 共计 {total_points} 个轨迹点 (分批大小: {split_count})", "INFO")
        
        start_t = time.time()
        for idx, point in enumerate(task_map['data']['pointsList']):
            if stop_event.is_set() or task_state.get("is_cancelled"):
                break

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
                logger.info(f"[{username_val}] 跑步任务结束: 成功 (模式: {route_type_val}, 里程: {mileage:.2f}km, 耗时: {duration:.1f}分钟)")
                
                # 获取该用户跑次统计数据
                total_runs = 0
                qualified_runs = 0
                try:
                    t_success, terms = await core.get_terms()
                    if t_success and terms:
                        curr_term_obj = YunCore.get_current_term_info(terms)
                        current_term = curr_term_obj['value']
                        h_success, h_data = await core.get_term_history(current_term)
                        if h_success and isinstance(h_data, list):
                            total_runs = len(h_data)
                            qualified_runs = sum(1 for r in h_data if str(r.get('qualified', '')) == '1' or r.get('qualified') is True or str(r.get('isQualified', '')) == '1' or r.get('isQualified') is True or str(r.get('qualifiedStatus', '')) in ['1', '合格'])
                            await log_step(f"当前学期统计：累计跑次 {total_runs} 次，有效合格跑次 {qualified_runs} 次", "SUCCESS")
                            # 持久化更新用户学期跑次缓存
                            try:
                                db_u = SessionLocal()
                                u_obj = db_u.query(User).filter(User.id == user_id_val).first()
                                if u_obj:
                                    u_obj.current_qualified_runs = qualified_runs
                                    u_obj.current_total_runs = total_runs
                                    u_obj.current_term_name = curr_term_obj.get('key', current_term)
                                    u_obj.term_runs_updated_at = datetime.datetime.now()
                                    db_u.commit()
                                db_u.close()
                            except Exception:
                                pass
                except Exception as e:
                    pass

                full_log_msg = f"选用路线: {route_filename}\n开始时间: {start_run_time_str}\n结束时间: {end_run_time_str}\n结算数据: {res}"
                if total_runs > 0:
                    stats_msg = f"🗺️ 选用路线: {route_filename}\n🏁 总计次数: {total_runs}次\n🎯 合格次数: {qualified_runs}次\n📅 开始时间: {start_run_time_str}\n⏳ 结束时间: {end_run_time_str}\n📄 结算数据: {res}"
                else:
                    stats_msg = f"🗺️ 选用路线: {route_filename}\n📅 开始时间: {start_run_time_str}\n⏳ 结束时间: {end_run_time_str}\n📄 结算数据: {res}"

                add_log(
                    user_id_val, "Success", full_log_msg, sched_id_val, 
                    current_qualified_runs=qualified_runs,
                    step_logs=steps_collected,
                    mileage=mileage,
                    duration=duration,
                    route_name=route_filename
                )
                if target_qq:
                    _dispatch_notify_success(target_qq, target_notify_type, username_val, mileage, duration, stats_msg)
                await log_step("任务圆满完成！", "SUCCESS")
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
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg)
    except Exception as e:
        error_msg = f"跑步中途异常: {e}"
        await log_step(error_msg, "ERROR")
        logger.warning(f"[{username_val}] 跑步任务结束: 异常中断 ({error_msg})")
        add_log(
            user_id_val, "Failed", error_msg, sched_id_val,
            step_logs=steps_collected,
            route_name=route_filename if 'route_filename' in locals() else None
        )
        if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg)
    finally:
        # 向当前所有连接的 subscriber 发送完成包
        for q in list(task_state.get("subscribers", [])):
            try:
                await q.put({"done": True})
            except Exception:
                pass
        ACTIVE_RUNNING_TASKS.pop(schedule_id, None)

def scan_and_run_schedules():
    """
    Cron Job scheduled every minute. Scans Schedules for matches to current HH:MM.
    """
    now = datetime.datetime.now()
    
    current_time_str = now.strftime("%H:%M")
    current_weekday = str(now.isoweekday())
    
    db: Session = SessionLocal()
    # Find active users with due and active schedules
    due_schedules = db.query(Schedule).join(User).filter(
        Schedule.is_active == True,
        Schedule.target_time == current_time_str
    ).all()
    
    for sched in due_schedules:
        # DB level Weekday filter validation
        if getattr(sched, 'run_days', None):
            allowed_days = [d.strip() for d in sched.run_days.split(',') if d.strip()]
            if allowed_days and current_weekday not in allowed_days:
                continue

        # Prevent running twice in the same minute
        if sched.last_run_time and sched.last_run_time.strftime("%Y-%m-%d %H:%M") == now.strftime("%Y-%m-%d %H:%M"):
            continue
            
        import random
        delay_secs = random.randint(0, sched.random_delay_minutes * 60) if sched.random_delay_minutes and sched.random_delay_minutes > 0 else 0
        
        if delay_secs > 0:
            import datetime as dt
            run_time = now + dt.timedelta(seconds=delay_secs)
            logger.info(f"Triggering automated run for User {sched.user.username} at {current_time_str} (Delayed randomly by {delay_secs//60}m {delay_secs%60}s to {run_time.strftime('%H:%M:%S')})")
            scheduler.add_job(
                run_job_for_user,
                'date',
                run_date=run_time,
                args=[sched.user_id, sched.id],
                misfire_grace_time=300 + delay_secs
            )
        else:
            logger.info(f"Triggering automated run for User {sched.user.username} at {current_time_str}")
            # Run in background via apscheduler executor
            scheduler.add_job(
                run_job_for_user,
                args=[sched.user_id, sched.id],
                misfire_grace_time=300
            )
    db.close()

def init_scheduler():
    scheduler.add_job(scan_and_run_schedules, 'cron', minute='*')
    scheduler.start()
