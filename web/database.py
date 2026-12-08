import json
import os
from dataclasses import asdict

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from core.cloud_accounts import ACCOUNT_WHITESPACE, CLOUD_ACCOUNT_DUPLICATE
from core.task_periods import parse_task_periods
from web.models import Base

os.makedirs("data", exist_ok=True)
SQLALCHEMY_DATABASE_URL = "sqlite:///./data/yun.db"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Only retained to reproduce the execution rules used by older databases.
_LEGACY_PERIOD_WINDOWS = {"morning": ("06:30", "07:50"), "night": ("19:00", "20:30")}
_LEGACY_PERIOD_TARGET = 30

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _sql_cloud_account(row=""):
    trim_characters = ", ".join(str(ord(character)) for character in ACCOUNT_WHITESPACE)
    return tuple(
        f"trim(coalesce({row}{column}, ''), char({trim_characters}))"
        for column in ("school_id", "yun_username")
    )


def _install_cloud_account_guards(conn):
    school, username = _sql_cloud_account()
    new_school, new_username = _sql_cloud_account("NEW.")
    old_school, old_username = _sql_cloud_account("OLD.")
    conn.execute(text(f"""
        CREATE TRIGGER IF NOT EXISTS users_cloud_account_insert
        BEFORE INSERT ON users
        WHEN {new_school} <> '' AND {new_username} <> ''
        BEGIN
            SELECT RAISE(ABORT, '{CLOUD_ACCOUNT_DUPLICATE}') WHERE EXISTS (
                SELECT 1 FROM users WHERE {school} = {new_school} AND {username} = {new_username}
            );
        END
    """))

    conn.execute(text(f"""
        CREATE TRIGGER IF NOT EXISTS users_cloud_account_update
        BEFORE UPDATE OF school_id, yun_username ON users
        WHEN {new_school} <> '' AND {new_username} <> ''
            AND ({new_school} <> {old_school} OR {new_username} <> {old_username})
        BEGIN
            SELECT RAISE(ABORT, '{CLOUD_ACCOUNT_DUPLICATE}') WHERE EXISTS (
                SELECT 1 FROM users
                WHERE {school} = {new_school} AND {username} = {new_username} AND id <> OLD.id
            );
        END
    """))

    complete_binding = f"{school} <> '' AND {username} <> ''"
    duplicate = conn.execute(text(f"""
        SELECT 1 FROM users WHERE {complete_binding}
        GROUP BY {school}, {username} HAVING count(*) > 1 LIMIT 1
    """)).first()
    if duplicate is None:
        conn.execute(text(f"""
            CREATE UNIQUE INDEX IF NOT EXISTS ux_users_cloud_account_key ON users ({school}, {username})
            WHERE {complete_binding}
        """))


def _legacy_custom_period(trigger, category, target):
    if not isinstance(trigger, str) or (target is not None and not isinstance(target, int)):
        return None
    if category is not None and not isinstance(category, str):
        return None
    category = (category or "").strip().lower()
    if category not in ("", "any", "auto", *_LEGACY_PERIOD_WINDOWS):
        return None
    window = _LEGACY_PERIOD_WINDOWS.get(category)
    if category == "auto":
        window = next((window for window in _LEGACY_PERIOD_WINDOWS.values() if window[0] <= trigger <= window[1]), None)
    start, end = window or ("00:00", "23:59")
    target = max(target or 0, 0)
    if window:
        target = min(target, _LEGACY_PERIOD_TARGET) if target else _LEGACY_PERIOD_TARGET

    try:
        return parse_task_periods([{
            "name": "时段 1" if window else "全天",
            "start": start,
            "end": end,
            "trigger_time": trigger,
            "target": target,
        }])[0]
    except ValueError:
        return None


def _migrate_legacy_schedule_periods(conn, schedule_columns, user_columns):
    conn.execute(text("CREATE TABLE IF NOT EXISTS app_schema_migrations (name TEXT NOT NULL PRIMARY KEY)"))
    migration = conn.execute(text("""
        INSERT OR IGNORE INTO app_schema_migrations (name) VALUES ('replace_legacy_school_schedule_presets')
    """))
    if migration.rowcount == 0:
        return

    legacy_column = "run_period" if "run_period" in schedule_columns else "NULL"
    schedules = conn.execute(text(f"""
        SELECT id, target_time, target_run_count, custom_periods, {legacy_column} FROM schedules
    """)).all()
    converted = []
    invalid = []
    for schedule_id, trigger, target, custom_periods, legacy_period in schedules:
        if custom_periods:
            try:
                saved = json.loads(custom_periods)
            except (TypeError, ValueError):
                continue
            if saved not in (None, []):
                continue
        period = _legacy_custom_period(trigger, legacy_period, target)
        if period is None:
            invalid.append({"id": schedule_id})
        else:
            converted.append({"id": schedule_id, "periods": json.dumps([asdict(period)], ensure_ascii=False)})

    if converted:
        conn.execute(text("UPDATE schedules SET custom_periods = :periods WHERE id = :id"), converted)
    if invalid:
        conn.execute(text("""
            UPDATE schedules SET is_active = 0, last_run_status = '配置待修复' WHERE id = :id AND is_active = 1
        """), invalid)

    if {"current_qualified_runs", "current_morning_runs", "current_night_runs"}.issubset(user_columns):
        # 旧合格总数只截断了两个分类的超额部分，原始合格数可由存量计数还原。
        conn.execute(text("""
            UPDATE users SET current_qualified_runs = current_qualified_runs
                + max(coalesce(current_morning_runs, 0) - :cap, 0)
                + max(coalesce(current_night_runs, 0) - :cap, 0)
            WHERE current_qualified_runs IS NOT NULL
        """), {"cap": _LEGACY_PERIOD_TARGET})


def ensure_schema_compatibility():
    with engine.begin() as conn:
        # 兼容 system_configs 表
        table_info = conn.execute(text("PRAGMA table_info(system_configs)")).fetchall()
        columns = {row[1] for row in table_info}
        if "run_coord_drift_meters" not in columns:
            conn.execute(text("ALTER TABLE system_configs ADD COLUMN run_coord_drift_meters FLOAT DEFAULT 3.0"))
        if "qq_bot_app_id" not in columns:
            conn.execute(text("ALTER TABLE system_configs ADD COLUMN qq_bot_app_id VARCHAR DEFAULT ''"))
        if "qq_bot_app_secret" not in columns:
            conn.execute(text("ALTER TABLE system_configs ADD COLUMN qq_bot_app_secret VARCHAR DEFAULT ''"))
            
        # 兼容 schedules 表
        sched_table_info = conn.execute(text("PRAGMA table_info(schedules)")).fetchall()
        sched_columns = {row[1] for row in sched_table_info}
        if "target_run_count" not in sched_columns:
            conn.execute(text("ALTER TABLE schedules ADD COLUMN target_run_count INTEGER DEFAULT 0"))
        if "custom_periods" not in sched_columns:
            conn.execute(text("ALTER TABLE schedules ADD COLUMN custom_periods JSON"))

        # 兼容 run_logs 表
        log_table_info = conn.execute(text("PRAGMA table_info(run_logs)")).fetchall()
        log_columns = {row[1] for row in log_table_info}
        if "schedule_id" not in log_columns:
            conn.execute(text("ALTER TABLE run_logs ADD COLUMN schedule_id INTEGER"))
        if "step_logs" not in log_columns:
            conn.execute(text("ALTER TABLE run_logs ADD COLUMN step_logs TEXT"))
        if "mileage" not in log_columns:
            conn.execute(text("ALTER TABLE run_logs ADD COLUMN mileage FLOAT"))
        if "duration" not in log_columns:
            conn.execute(text("ALTER TABLE run_logs ADD COLUMN duration FLOAT"))
        if "route_name" not in log_columns:
            conn.execute(text("ALTER TABLE run_logs ADD COLUMN route_name VARCHAR"))

        # 清洗旧版冗长状态
        conn.execute(text("UPDATE schedules SET last_run_status = '已达标' WHERE last_run_status LIKE '%Target Reached%'"))

        # 兼容 users 表学期跑次统计字段
        user_table_info = conn.execute(text("PRAGMA table_info(users)")).fetchall()
        user_columns = {row[1] for row in user_table_info}
        if "daily_run_limit" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN daily_run_limit INTEGER NOT NULL DEFAULT 0 CHECK (daily_run_limit >= 0)"))
        if "current_qualified_runs" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN current_qualified_runs INTEGER DEFAULT 0"))
        if "current_effective_runs" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN current_effective_runs INTEGER"))
        if "current_total_runs" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN current_total_runs INTEGER DEFAULT 0"))
        if "term_qualified_minutes" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN term_qualified_minutes JSON"))
        if "term_effective_minutes" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN term_effective_minutes JSON"))
        if "current_term_name" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN current_term_name VARCHAR DEFAULT ''"))
        if "term_runs_updated_at" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN term_runs_updated_at DATETIME"))
        if "term_sync_status" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN term_sync_status VARCHAR DEFAULT 'success'"))
        if "term_sync_error" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN term_sync_error TEXT DEFAULT ''"))
        if {"school_id", "yun_username"}.issubset(user_columns):
            _install_cloud_account_guards(conn)

        _migrate_legacy_schedule_periods(conn, sched_columns, user_columns)

        # 兼容 user_faces 表 file_hash、scene_type 及轮换使用字段
        face_table_info = conn.execute(text("PRAGMA table_info(user_faces)")).fetchall()
        face_columns = {row[1] for row in face_table_info}
        if "file_hash" not in face_columns:
            conn.execute(text("ALTER TABLE user_faces ADD COLUMN file_hash VARCHAR(64) DEFAULT ''"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_faces_file_hash ON user_faces(file_hash)"))
        if "scene_type" not in face_columns:
            conn.execute(text("ALTER TABLE user_faces ADD COLUMN scene_type VARCHAR(20) DEFAULT 'morning'"))
            scene_condition = ""
        else:
            scene_condition = "WHERE scene_type IS NULL OR scene_type NOT IN ('morning', 'night')"
        if "use_count" not in face_columns:
            conn.execute(text("ALTER TABLE user_faces ADD COLUMN use_count INTEGER DEFAULT 0"))
        if "last_used_at" not in face_columns:
            conn.execute(text("ALTER TABLE user_faces ADD COLUMN last_used_at DATETIME"))
        legacy_faces = conn.execute(text(f"SELECT id, brightness, check_detail FROM user_faces {scene_condition}")).all()
        if legacy_faces:
            from core.face_service import infer_stored_scene

            conn.execute(text("UPDATE user_faces SET scene_type = :scene WHERE id = :id"), [
                {"id": face_id, "scene": infer_stored_scene(brightness, detail)}
                for face_id, brightness, detail in legacy_faces
            ])
        conn.execute(text("UPDATE user_faces SET use_count = 0 WHERE use_count IS NULL"))

        try:
            import hashlib
            project_root = os.path.dirname(os.path.dirname(__file__))
            empty_hash_faces = conn.execute(
                text("SELECT id, file_path FROM user_faces WHERE file_hash IS NULL OR file_hash = ''")
            ).fetchall()
            for fid, fpath in empty_hash_faces:
                clean_p = (fpath or "").replace("\\", "/").lstrip("/")
                abs_p = os.path.normpath(os.path.join(project_root, "data", clean_p))
                if os.path.isfile(abs_p):
                    try:
                        with open(abs_p, "rb") as fp:
                            computed_hash = hashlib.sha256(fp.read()).hexdigest()
                        conn.execute(
                            text("UPDATE user_faces SET file_hash = :h WHERE id = :id"),
                            {"h": computed_hash, "id": fid}
                        )
                    except Exception:
                        pass
        except Exception:
            pass

def init_db():
    Base.metadata.create_all(bind=engine)
    ensure_schema_compatibility()
