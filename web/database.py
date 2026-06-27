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

def init_db():
    Base.metadata.create_all(bind=engine)
    ensure_schema_compatibility()
