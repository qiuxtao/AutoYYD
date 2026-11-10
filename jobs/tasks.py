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
from web import models
from web.models import Schedule, User, RunLog, SystemConfig, UserFace, get_or_create_system_config
from core.auth import AuthManager
from core.yun import YunCore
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
        
        # 每次执行任务前自动获取并同步最新版本号
        await log_step("正在检查并获取云运动最新版本号...", "INFO")
        from core.version import get_latest_app_version
        app_edition = await get_latest_app_version(db=db, force_refresh=True)
        await log_step(f"当前使用的云运动版本号: {app_edition}", "INFO")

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

        # 提取用户配置且通过质检的人脸照片 (并校验物理文件实际存在)
        face_records = db.query(UserFace).filter(
            UserFace.user_id == user.id,
            UserFace.is_qualified == True
        ).all()
        project_root_pre = os.path.dirname(os.path.dirname(__file__))
        valid_face_paths = []
        for f in face_records:
            clean_rel = (f.file_path or "").replace("\\", "/").lstrip("/")
            abs_p = os.path.normpath(os.path.join(project_root_pre, "data", clean_rel))
            if os.path.isfile(abs_p):
                valid_face_paths.append(clean_rel)
            else:
                logger.warning(f"[{user.username}] 人脸记录 #{f.id} 物理文件不存在: {abs_p}")
        user_face_paths = valid_face_paths

        # 缓存关闭 DB 前的所有必要数据，防止 Session 关闭后懒加载报错
        user_id_val = user.id
        sched_id_val = sched.id
        yun_username_val = user.yun_username
        device_id_val = user.device_id
        device_name_val = user.device_name
        uuid_val = user.uuid
        yun_token_val = user.yun_token
        route_type_val = sched.route_type
        user_face_paths_val = list(user_face_paths)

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
        success, msg = await core.init_run_info()
        if not success:
            error_msg = f"初始化运行参数失败: {msg}"
            logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
            await log_step(error_msg, "ERROR")
            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg)
            return
        await log_step("初始化运动参数成功", "INFO")

        # 人脸核验前置门禁检查与状态追踪
        run_face_status = getattr(core, "runFaceStatus", "N")
        face_verify_info = "免核验 (学校未开启)" if run_face_status != 'Y' else "要求核验 (等待触发)"
        if run_face_status == 'Y':
            await log_step("⚠️ 学校打卡任务已开启【强制人脸核验】(runFaceStatus=Y)", "WARN")
            if not user_face_paths_val:
                error_msg = "该学校任务要求人脸核验，但当前账号尚未配置合格人脸照片！已提前中止起跑，请前往【账号管理 -> 人脸管理】上传免冠自拍照。"
                logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
                await log_step(error_msg, "ERROR")
                add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
                if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info="拦截 (未配置合格自拍)")
                return
            await log_step(f"已检测到该账号绑定了 {len(user_face_paths_val)} 张合格人脸照片，将在打卡途中自动调度核验", "INFO")
        else:
            await log_step("学校打卡任务未要求人脸核验 (runFaceStatus=N)", "INFO")

        await log_step("正在向服务器申请创建跑步记录 (start_run)...", "INFO")
        success, msg = await core.start_run()
        if not success:
            error_msg = f"创建跑步记录失败: {msg}"
            logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
            await log_step(error_msg, "ERROR")
            add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected)
            if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info=face_verify_info)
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
                        if not user_face_paths_val:
                            raise FileNotFoundError("用户未配置通过质检的人脸照片或照片物理文件均已丢失")
                        selected_rel_path = random.choice(user_face_paths_val)
                        project_root = os.path.dirname(os.path.dirname(__file__))
                        clean_rel = selected_rel_path.replace("\\", "/").lstrip("/")
                        abs_face_path = os.path.normpath(os.path.join(project_root, "data", clean_rel))
                        if not os.path.isfile(abs_face_path):
                            raise FileNotFoundError(f"人脸照片物理文件丢失: {selected_rel_path}")
                        
                        with open(abs_face_path, "rb") as f_img:
                            face_bytes = f_img.read()
                        import base64
                        face_b64 = base64.b64encode(face_bytes).decode("ascii")

                        await log_step("正在向云运动服务器提交人脸核验 (/run/appFace/runFaceInfoComparison)...", "INFO")
                        f_ok, f_msg, _ = await core.compare_face(face_b64)
                        if f_ok:
                            photo_name = os.path.basename(selected_rel_path)
                            face_verify_info = f"比对通过 (status=Y, 照片: {photo_name})"
                            await log_step(f"[人脸核验] 服务端比对通过 (status=Y)：{f_msg}，继续正常跑步", "SUCCESS")
                        else:
                            face_verify_info = f"比对未通过 ({f_msg})"
                            error_msg = f"[人脸核验未通过] 服务端反馈: {f_msg}。为防被判作弊，打卡已主动终止！"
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
        if getattr(core, "runFaceStatus", "N") == 'Y' and not face_triggered and user_face_paths_val:
            await log_step("[人脸核验] 轨迹点未完全覆盖预设距离窗口，在结算前执行合规人脸比对...", "INFO")
            try:
                selected_rel_path = random.choice(user_face_paths_val)
                project_root = os.path.dirname(os.path.dirname(__file__))
                abs_face_path = os.path.join(project_root, "data", selected_rel_path)
                with open(abs_face_path, "rb") as f_img:
                    face_bytes = f_img.read()
                import base64
                face_b64 = base64.b64encode(face_bytes).decode("ascii")
                f_ok, f_msg, _ = await core.compare_face(face_b64)
                if not f_ok:
                    face_verify_info = f"比对未通过 ({f_msg})"
                    error_msg = f"[人脸核验未通过] 服务端反馈: {f_msg}，已终止结算！"
                    logger.warning(f"[{username_val}] 跑步任务结束: 失败 ({error_msg})")
                    await log_step(error_msg, "ERROR")
                    add_log(user_id_val, "Failed", error_msg, sched_id_val, step_logs=steps_collected, route_name=route_filename)
                    if target_qq: _dispatch_notify_failed(target_qq, target_notify_type, username_val, error_msg, face_info=face_verify_info)
                    return
                face_triggered = True
                photo_name = os.path.basename(selected_rel_path)
                face_verify_info = f"比对通过 (status=Y, 补齐核验, 照片: {photo_name})"
                await log_step("[人脸核验] 补齐核验通过 (status=Y)，准备发送结算信号", "SUCCESS")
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

                full_log_msg = f"选用路线: {route_filename}\n人脸核验: {face_verify_info}\n开始时间: {start_run_time_str}\n结束时间: {end_run_time_str}\n结算数据: {res}"
                if total_runs > 0:
                    stats_msg = f"🗺️ 选用路线: {route_filename}\n🏁 总计次数: {total_runs}次\n🎯 合格次数: {qualified_runs}次\n📅 开始时间: {start_run_time_str}\n⏳ 结束时间: {end_run_time_str}\n📄 结算数据: {res}"
                else:
                    stats_msg = f"🗺️ 选用路线: {route_filename}\n📅 开始时间: {start_run_time_str}\n⏳ 结束时间: {end_run_time_str}\n📄 结算数据: {res}"

                await log_step("任务圆满完成！", "SUCCESS")
                add_log(
                    user_id_val, "Success", full_log_msg, sched_id_val, 
                    current_qualified_runs=qualified_runs,
                    step_logs=steps_collected,
                    mileage=mileage,
                    duration=duration,
                    route_name=route_filename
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
    shanghai_tz = pytz.timezone('Asia/Shanghai')
    now = datetime.datetime.now(shanghai_tz)
    
    current_time_str = now.strftime("%H:%M")
    current_weekday = str(now.isoweekday())
    
    db: Session = SessionLocal()
    try:
        # 查询设定时间与当前北京时间匹配的所有计划，进行精细化判定与诊断
        matched_schedules = db.query(Schedule).filter(
            Schedule.target_time == current_time_str
        ).all()
        
        for sched in matched_schedules:
            if not sched.user:
                continue
            username = sched.user.username
            
            # 1. 检查计划是否激活
            if not sched.is_active:
                logger.warning(f"[定时调度跳过] 计划 #{sched.id} (用户: {username}) 到达设定时间 {current_time_str}，但该计划未启用 (is_active=False，状态: {sched.last_run_status})，请在任务管理中开启开关")
                continue
                
            # 2. 检查星期是否在执行周期内
            if getattr(sched, 'run_days', None):
                allowed_days = [d.strip() for d in sched.run_days.split(',') if d.strip()]
                if allowed_days and current_weekday not in allowed_days:
                    logger.info(f"[定时调度跳过] 计划 #{sched.id} (用户: {username}) 设定时间为 {current_time_str}，但今天(周{current_weekday})不在允许执行周期 {allowed_days} 中")
                    continue
                    
            # 3. 防止同一分钟重复触发
            if sched.last_run_time and sched.last_run_time.strftime("%Y-%m-%d %H:%M") == now.strftime("%Y-%m-%d %H:%M"):
                continue
                
            # 4. 随机延迟与任务派发
            delay_secs = random.randint(0, sched.random_delay_minutes * 60) if sched.random_delay_minutes and sched.random_delay_minutes > 0 else 0
            if delay_secs > 0:
                import datetime as dt
                run_time = now + dt.timedelta(seconds=delay_secs)
                logger.info(f"[定时任务触发] 用户 [{username}] 计划 #{sched.id} 命中设定时间 {current_time_str} (随机延迟 {delay_secs//60}分{delay_secs%60}秒，预计起跑时间: {run_time.strftime('%H:%M:%S')})")
                scheduler.add_job(
                    run_job_for_user,
                    'date',
                    run_date=run_time,
                    args=[sched.user_id, sched.id],
                    misfire_grace_time=300 + delay_secs
                )
            else:
                logger.info(f"[定时任务触发] 用户 [{username}] 计划 #{sched.id} 命中设定时间 {current_time_str}，立即启动打卡")
                scheduler.add_job(
                    run_job_for_user,
                    args=[sched.user_id, sched.id],
                    misfire_grace_time=300
                )
    except Exception as e:
        logger.error(f"扫描定时计划异常: {e}")
    finally:
        db.close()

def init_scheduler():
    scheduler.add_job(scan_and_run_schedules, 'cron', minute='*')
    scheduler.start()
