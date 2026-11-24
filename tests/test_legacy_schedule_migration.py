from datetime import datetime

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from core.task_periods import parse_task_periods, period_counts
from web import database, models


def _database(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    monkeypatch.setattr(database, "engine", engine)
    models.Base.metadata.create_all(engine)
    return engine


def test_school_periods_migrate_once_to_existing_execution_windows(tmp_path, monkeypatch):
    engine = _database(tmp_path, monkeypatch)
    custom = [{"name": "午间训练", "start": "11:30", "end": "14:00", "trigger_time": "12:10", "target": 17}]
    synced_at = datetime(2026, 11, 24, 7, 0)
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE schedules ADD COLUMN run_period VARCHAR(20)"))
        connection.execute(text("ALTER TABLE users ADD COLUMN current_morning_runs INTEGER DEFAULT 0"))
        connection.execute(text("ALTER TABLE users ADD COLUMN current_night_runs INTEGER DEFAULT 0"))
    with Session(engine) as db:
        db.add(models.User(
            id=1, username="old", current_qualified_runs=42, current_total_runs=71,
            current_term_name="秋季", term_qualified_minutes={"05:45": 10},
            term_runs_updated_at=synced_at, term_sync_status="failed", term_sync_error="旧错误",
        ))
        db.add_all([
            models.Schedule(id=1, user_id=1, target_time="06:45", target_run_count=40),
            models.Schedule(id=2, user_id=1, target_time="19:10", target_run_count=0, is_active=False),
            models.Schedule(id=3, user_id=1, target_time="10:00", target_run_count=9),
            models.Schedule(id=4, user_id=1, target_time="06:45", target_run_count=12),
            models.Schedule(id=5, user_id=1, target_time="11:45", target_run_count=22),
            models.Schedule(id=6, user_id=1, target_time="6:45", target_run_count=20),
            models.Schedule(id=7, user_id=1, target_time="12:10", custom_periods=custom),
            models.Schedule(id=8, user_id=1, target_time="19:10", target_run_count=7),
            models.Schedule(id=9, user_id=1, target_time="06:50", target_run_count=8, custom_periods=[]),
        ])
        db.flush()
        db.execute(text("UPDATE users SET current_morning_runs = 35, current_night_runs = 12 WHERE id = 1"))
        db.execute(text("UPDATE schedules SET run_period = 'morning' WHERE id IN (1, 7)"))
        db.execute(text("UPDATE schedules SET run_period = 'night' WHERE id IN (5, 8)"))
        db.execute(text("UPDATE schedules SET run_period = 'auto' WHERE id IN (2, 3)"))
        db.execute(text("UPDATE schedules SET run_period = 'any' WHERE id = 4"))
        db.execute(text("UPDATE schedules SET run_period = '  ' WHERE id = 9"))
        db.commit()

    database.ensure_schema_compatibility()

    with Session(engine) as db:
        schedules = {schedule.id: schedule for schedule in db.scalars(select(models.Schedule))}
        windows = [parse_task_periods(schedules[i].custom_periods)[0] for i in (1, 2, 3, 4, 8, 9)]
        assert [(p.name, p.start, p.end, p.trigger_time, p.target) for p in windows] == [
            ("时段 1", "06:30", "07:50", "06:45", 30),
            ("时段 1", "19:00", "20:30", "19:10", 30),
            ("全天", "00:00", "23:59", "10:00", 9),
            ("全天", "00:00", "23:59", "06:45", 12),
            ("时段 1", "19:00", "20:30", "19:10", 7),
            ("全天", "00:00", "23:59", "06:50", 8),
        ]
        assert period_counts((windows[0],), {"05:45": 10, "06:45": 1, "07:55": 3}) == [1]
        assert schedules[1].is_active and not schedules[2].is_active
        assert schedules[5].custom_periods is None and not schedules[5].is_active
        assert schedules[6].custom_periods is None and not schedules[6].is_active
        assert schedules[5].last_run_status == schedules[6].last_run_status == "配置待修复"
        assert schedules[7].custom_periods == custom and schedules[7].is_active
        user = db.get(models.User, 1)
        assert (user.current_qualified_runs, user.current_total_runs, user.current_term_name) == (47, 71, "秋季")
        assert user.term_qualified_minutes == {"05:45": 10} and user.term_runs_updated_at == synced_at
        assert user.term_sync_status == "failed" and user.term_sync_error == "旧错误"

        # A new sync survives startup even though the legacy database retains its old physical columns.
        user.current_qualified_runs = 65
        user.term_qualified_minutes = {"06:45": 1}
        user.term_sync_status = "success"
        db.commit()

    database.ensure_schema_compatibility()

    with Session(engine) as db:
        user = db.get(models.User, 1)
        assert (user.current_qualified_runs, user.term_qualified_minutes, user.term_sync_status) == (
            65, {"06:45": 1}, "success",
        )
        assert db.get(models.Schedule, 7).custom_periods == custom


def test_previous_schema_without_a_category_defaults_to_all_day(tmp_path, monkeypatch):
    engine = _database(tmp_path, monkeypatch)
    with Session(engine) as db:
        db.add(models.User(id=1, username="old", current_qualified_runs=5))
        db.add(models.Schedule(id=1, user_id=1, target_time="06:45", target_run_count=16, run_days="2,5"))
        db.commit()
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE schedules DROP COLUMN custom_periods"))

    database.ensure_schema_compatibility()

    with Session(engine) as db:
        schedule = db.get(models.Schedule, 1)
        assert schedule.custom_periods == [{
            "name": "全天", "start": "00:00", "end": "23:59", "trigger_time": "06:45", "target": 16,
        }]
        assert schedule.run_days == "2,5" and schedule.is_active
        assert db.get(models.User, 1).current_qualified_runs == 5
