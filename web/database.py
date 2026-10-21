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
            
        # 兼容 schedules 表
        sched_table_info = conn.execute(text("PRAGMA table_info(schedules)")).fetchall()
        sched_columns = {row[1] for row in sched_table_info}
        if "target_run_count" not in sched_columns:
            conn.execute(text("ALTER TABLE schedules ADD COLUMN target_run_count INTEGER DEFAULT 0"))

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
        if "current_qualified_runs" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN current_qualified_runs INTEGER DEFAULT 0"))
        if "current_total_runs" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN current_total_runs INTEGER DEFAULT 0"))
        if "current_term_name" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN current_term_name VARCHAR DEFAULT ''"))
        if "term_runs_updated_at" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN term_runs_updated_at DATETIME"))
        if "term_sync_status" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN term_sync_status VARCHAR DEFAULT 'success'"))
        if "term_sync_error" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN term_sync_error TEXT DEFAULT ''"))

def init_db():
    Base.metadata.create_all(bind=engine)
    ensure_schema_compatibility()
