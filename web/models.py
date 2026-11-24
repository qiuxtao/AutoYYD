from sqlalchemy import CheckConstraint, Column, Date, Integer, String, Boolean, ForeignKey, DateTime, Float, JSON, Text
from sqlalchemy.orm import relationship
from sqlalchemy.ext.declarative import declarative_base
from datetime import datetime

Base = declarative_base()

class User(Base):
    __tablename__ = 'users'
    __table_args__ = (CheckConstraint("daily_run_limit >= 0"),)
    
    id = Column(Integer, primary_key=True, index=True)
    # 登录 Web 面板用的账号密码
    username = Column(String, unique=True, index=True)
    password_hash = Column(String)
    
    # 云运动登录信息
    yun_username = Column(String)
    yun_password = Column(String)
    daily_run_limit = Column(Integer, nullable=False, default=0, server_default="0")
    
    # 缓存下来的云运动 Token
    yun_token = Column(String, default="")
    
    # QQ机器人推送关联的QQ号（留空不推）
    qq_number = Column(String, default="")
    # 推送类型: 'private' 或 'group'
    qq_notify_type = Column(String, default="private")
    
    # 学区信息
    school_id = Column(String, default="")
    school_host = Column(String, default="")
    school_name = Column(String, default="")
    
    # 每个用户独立绑定的设备信息（防止风控）
    device_id = Column(String)
    device_name = Column(String)
    uuid = Column(String)
    sys_edition = Column(String, default="14")
    
    
    # 统一推送源外键关联
    push_group_id = Column(Integer, ForeignKey('push_groups.id'), nullable=True)

    # 学期跑次统计缓存
    current_qualified_runs = Column(Integer, default=0) # 当前学期有效合格跑次
    current_morning_runs = Column(Integer, default=0)   # 当前学期晨跑合格跑次
    current_night_runs = Column(Integer, default=0)     # 当前学期夜跑合格跑次
    current_total_runs = Column(Integer, default=0)     # 当前学期总跑次
    term_qualified_minutes = Column(JSON(none_as_null=True), nullable=True)  # 合格记录按 HH:MM 缓存，NULL 表示未同步
    current_term_name = Column(String, default="")      # 当前学期名称
    term_runs_updated_at = Column(DateTime, nullable=True) # 上次同步时间
    term_sync_status = Column(String, default="success")   # 同步状态: success / failed
    term_sync_error = Column(String, default="")           # 同步失败具体原因

    # 外键关联
    schedules = relationship("Schedule", back_populates="user", cascade="all, delete-orphan")
    run_logs = relationship("RunLog", back_populates="user", cascade="all, delete-orphan")
    push_group = relationship("PushGroup", back_populates="users")
    faces = relationship("UserFace", back_populates="user", cascade="all, delete-orphan")

class UserFace(Base):
    __tablename__ = 'user_faces'
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete="CASCADE"), nullable=False)
    file_path = Column(String, nullable=False)   # 存储相对路径: faces/{user_id}/{filename}
    filename = Column(String, nullable=False)    # 原始文件名或展示名
    file_size_kb = Column(Float, default=0.0)    # 压缩后实际体积 (KB)
    file_hash = Column(String(64), index=True, default="") # 文件内容 SHA-256 哈希去重
    width = Column(Integer, default=0)
    height = Column(Integer, default=0)
    aspect_ratio = Column(Float, default=1.0)
    brightness = Column(Float, default=0.0)      # 质检亮度分
    contrast = Column(Float, default=0.0)        # 质检对比度分
    is_qualified = Column(Boolean, default=True) # 是否达标
    check_detail = Column(Text, default="")      # 质检指标 JSON
    scene_type = Column(String(20), default="morning") # 适用时段: 'morning' (晨跑), 'night' (夜跑)
    use_count = Column(Integer, default=0)          # 累计核验使用次数
    last_used_at = Column(DateTime, nullable=True)  # 最近一次核验使用时间
    created_at = Column(DateTime, default=datetime.now)

    user = relationship("User", back_populates="faces")

class PushGroup(Base):
    __tablename__ = 'push_groups'
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(50), nullable=False) # 推送组自定义名称
    qq_number = Column(String, default="")
    qq_notify_type = Column(String, default="private")
    
    users = relationship("User", back_populates="push_group")


class Schedule(Base):
    __tablename__ = 'schedules'
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'))
    
    # 定时运行时间段 例如 "06:30", "18:00"
    target_time = Column(String)
    
    # 任务组绑定标识（用纯UUID字符串或者空值兼容老的独立记录）
    group_id = Column(String, index=True)
    
    # 任务组别名
    group_name = Column(String(50), default="未命名任务组")
    
    # 用户独立开关
    is_active = Column(Boolean, default=True)
    
    # 允许运行的周几列表，以逗号分隔，默认全量 (1=一, 7=日)
    run_days = Column(String(50), default="1,2,3,4,5,6,7")
    
    # 使用哪条跑步路线 (tasks_fch / tasks_txl / tasks_xc 等)
    route_type = Column(String, default="tasks_youdian")
    
    # 防止规律性风控的随机延迟执行范围 (分钟)
    random_delay_minutes = Column(Integer, default=0)
    
    # 限制的目标运行次数 (0 表示无限制)
    target_run_count = Column(Integer, default=0)

    # 跑步时段: 'morning' (晨跑), 'night' (夜跑), 'any' (不限), 'auto' (按时间自动推导)
    run_period = Column(String(20), default="auto")
    custom_periods = Column(JSON(none_as_null=True), nullable=True)  # 独立时段、触发时间和目标次数
    
    # 最新一次执行状态记录
    last_run_status = Column(String, default="未运行")
    last_run_time = Column(DateTime, nullable=True)
    
    user = relationship("User", back_populates="schedules")
    run_logs = relationship("RunLog", back_populates="schedule")


class DailyAutoRun(Base):
    __tablename__ = "daily_auto_runs"
    __table_args__ = (CheckConstraint("state IN ('running', 'pending', 'qualified')"),)

    school_id = Column(String, primary_key=True)
    yun_username = Column(String, primary_key=True)
    business_date = Column(Date, primary_key=True, index=True)
    state = Column(String, nullable=False)
    owner_token = Column(String)
    record_id = Column(String)
    # 计划或本地账号删除后，当日额度仍属于同一个云运动账号。
    schedule_id = Column(Integer)


class DailyQualifiedRun(Base):
    __tablename__ = "daily_qualified_runs"

    school_id = Column(String, primary_key=True)
    yun_username = Column(String, primary_key=True)
    business_date = Column(Date, primary_key=True, index=True)
    record_id = Column(String, primary_key=True)


class RunLog(Base):
    __tablename__ = 'run_logs'
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'))
    schedule_id = Column(Integer, ForeignKey('schedules.id', ondelete='SET NULL'), nullable=True, index=True)
    
    run_time = Column(DateTime, default=datetime.now)
    status = Column(String) # "Success", "Failed"
    message = Column(String) # 包含距离、配速 或 错误日志详情
    
    # 结构化运行信息
    step_logs = Column(Text, nullable=True) # 存储运行过程所有步骤日志 JSON: [{"time": "...", "level": "...", "msg": "..."}]
    mileage = Column(Float, nullable=True) # 单次实际里程 (km)
    duration = Column(Float, nullable=True) # 单次实际耗时 (分钟)
    route_name = Column(String, nullable=True) # 选用路线文件名/名称
    
    user = relationship("User", back_populates="run_logs")
    schedule = relationship("Schedule", back_populates="run_logs")
class SystemConfig(Base):
    __tablename__ = 'system_configs'
    
    id = Column(Integer, primary_key=True, index=True)
    
    # [WebAdmin]
    web_admin_username = Column(String, default="admin")
    web_admin_password = Column(String, default="admin")
    
    # [QQBot] (接入QQ开放平台机器人 OpenAPI)
    qq_bot_app_id = Column(String, default="")
    qq_bot_app_secret = Column(String, default="")
    
    # [TGBot]
    tg_bot_token = Column(String, default="")
    tg_bot_proxy = Column(String, default="")
    
    # [Yun]
    yun_public_key = Column(String, default="BDdKFsuBf51UObke1pEgfER17biBg/5r8slqE4s8oOa8lVesWgIUxsRc+AmZ72GcuJ56f7avnyJe3CJY4n00LU4=")
    yun_private_key = Column(String, default="P3s0+rMuY4Nt5cUWuOCjMhDzVNdom+W0RvdV6ngM+/E=")
    yun_cipherkey = Column(String, default="JXhWGZjmhhXN+nt8nLpNxA==")
    yun_cipherkey_encrypted = Column(String, default="BGfbsG9EkXz5KeCva8E0MisBeS6bhBEDId3VXeIuBoiBMZU0Mosv7PqKsvqxZ3PjkUlsjzh09Se629SWW45XP4TIUeXoLpYzgk5fAMbg0VNVnXuLH9xVzdHAeM+1qJrgvwwkwio85/DnrP1aArvVQrw3N4xd5tugqQ==")
    yun_md5key = Column(String, default="pie0hDSfMRINRXc7s1UIXfkE")
    yun_platform = Column(String, default="android")
    yun_app_edition = Column(String, nullable=True)
    yun_school_login_url = Column(String, default="appLogin")
    
    # [Run]
    run_cadence_min_offset = Column(String, default="30")
    run_cadence_max_offset = Column(String, default="-150")
    run_split_count = Column(Integer, default=10)
    run_strides = Column(String, default="0.8")
    run_enable_coord_drift = Column(Boolean, default=True)
    run_coord_drift_meters = Column(Float, default=3.0)
    run_enable_duration_random = Column(Boolean, default=True)
    run_enable_cadence_random = Column(Boolean, default=True)

def get_or_create_system_config(db):
    """
    获取系统配置，如果不存在或关键字段为空（因旧版迁移残留），则自动修复为默认值并写回数据库。
    这保证了整个系统在任何地方读取的配置都是完整的，彻底告别空字符串崩溃问题。
    """
    config = db.query(SystemConfig).first()
    if not config:
        config = SystemConfig()
        db.add(config)
        dirty = True
    else:
        dirty = False
        
    # [Yun keys auto-heal]
    if not config.yun_public_key or not config.yun_public_key.strip():
        config.yun_public_key = "BDdKFsuBf51UObke1pEgfER17biBg/5r8slqE4s8oOa8lVesWgIUxsRc+AmZ72GcuJ56f7avnyJe3CJY4n00LU4="
        dirty = True
    if not config.yun_private_key or not config.yun_private_key.strip():
        config.yun_private_key = "P3s0+rMuY4Nt5cUWuOCjMhDzVNdom+W0RvdV6ngM+/E="
        dirty = True
    if not config.yun_cipherkey or not config.yun_cipherkey.strip():
        config.yun_cipherkey = "JXhWGZjmhhXN+nt8nLpNxA=="
        dirty = True
    if not config.yun_cipherkey_encrypted or not config.yun_cipherkey_encrypted.strip():
        config.yun_cipherkey_encrypted = "BGfbsG9EkXz5KeCva8E0MisBeS6bhBEDId3VXeIuBoiBMZU0Mosv7PqKsvqxZ3PjkUlsjzh09Se629SWW45XP4TIUeXoLpYzgk5fAMbg0VNVnXuLH9xVzdHAeM+1qJrgvwwkwio85/DnrP1aArvVQrw3N4xd5tugqQ=="
        dirty = True
    if not config.yun_md5key or not config.yun_md5key.strip():
        config.yun_md5key = "pie0hDSfMRINRXc7s1UIXfkE"
        dirty = True
    if not config.yun_platform or not config.yun_platform.strip():
        config.yun_platform = "android"
        dirty = True
    if not config.yun_app_edition or not config.yun_app_edition.strip():
        from core.version import get_latest_app_version_sync
        config.yun_app_edition = get_latest_app_version_sync()
        dirty = True
    if not config.yun_school_login_url or not config.yun_school_login_url.strip():
        config.yun_school_login_url = "appLogin"
        dirty = True
        
    # [Run keys auto-heal]
    if not config.run_cadence_min_offset or not str(config.run_cadence_min_offset).strip():
        config.run_cadence_min_offset = "30"
        dirty = True
    if not config.run_cadence_max_offset or not str(config.run_cadence_max_offset).strip():
        config.run_cadence_max_offset = "-150"
        dirty = True
    if not config.run_strides or not str(config.run_strides).strip():
        config.run_strides = "0.8"
        dirty = True
    if config.run_split_count is None:
        config.run_split_count = 10
        dirty = True
    try:
        drift_meters = float(config.run_coord_drift_meters)
    except (TypeError, ValueError):
        drift_meters = 3.0
        dirty = True
    if drift_meters != drift_meters or drift_meters < 0:
        drift_meters = 3.0
        dirty = True
    if drift_meters > 15:
        drift_meters = 15.0
        dirty = True
    if config.run_coord_drift_meters != drift_meters:
        config.run_coord_drift_meters = drift_meters
        dirty = True
        
    # [Boolean auto-heal] 只修复 None（迁移缺失），不覆盖用户主动设为 False 的情况
    if config.run_enable_coord_drift is None:
        config.run_enable_coord_drift = True
        dirty = True
    if config.run_enable_duration_random is None:
        config.run_enable_duration_random = True
        dirty = True
    if config.run_enable_cadence_random is None:
        config.run_enable_cadence_random = True
        dirty = True
        
    if dirty:
        db.commit()
        db.refresh(config)
        
    return config
