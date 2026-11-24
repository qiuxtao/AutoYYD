from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
import os
from web.models import Base

os.makedirs("data", exist_ok=True)
SQLALCHEMY_DATABASE_URL = "sqlite:///./data/yun.db"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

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
        if "run_period" not in sched_columns:
            conn.execute(text("ALTER TABLE schedules ADD COLUMN run_period VARCHAR(20) DEFAULT 'auto'"))
        if "custom_periods" not in sched_columns:
            conn.execute(text("ALTER TABLE schedules ADD COLUMN custom_periods JSON"))
        conn.execute(text("UPDATE schedules SET run_period = 'auto' WHERE run_period IS NULL OR run_period = ''"))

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
        if "current_morning_runs" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN current_morning_runs INTEGER DEFAULT 0"))
        if "current_night_runs" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN current_night_runs INTEGER DEFAULT 0"))
        if "current_total_runs" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN current_total_runs INTEGER DEFAULT 0"))
        if "term_qualified_minutes" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN term_qualified_minutes JSON"))
        if "current_term_name" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN current_term_name VARCHAR DEFAULT ''"))
        if "term_runs_updated_at" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN term_runs_updated_at DATETIME"))
        if "term_sync_status" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN term_sync_status VARCHAR DEFAULT 'success'"))
        if "term_sync_error" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN term_sync_error TEXT DEFAULT ''"))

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
