import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core import version
from core.yun import YunCore
from jobs import tasks
from jobs.automatic_schedules import AutomaticStart
from jobs.daily_quota import SHANGHAI_TZ, account_key, confirmed_count, get_day
from web import database, models
from web.dependencies import check_admin
from web.routers import schedules


@pytest.fixture
def runner(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'runner.db'}")
    models.Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    now = SHANGHAI_TZ.localize(datetime(2026, 11, 24, 6, 45))
    scenario = SimpleNamespace(
        now=now, history=(True, []), reads=[], starts=0, remote_id=None, timeout=False, start_time=None,
        effective_total=0,
    )

    class Cloud(YunCore):
        def __init__(self, *args):
            self.crsRunRecordId = None

        async def init_run_info(self):
            return True, ""

        async def get_automatic_run_history(self, day, *, terms=None):
            scenario.reads.append(day)
            return scenario.history

        async def get_current_effective_runs(self):
            return scenario.effective_total

        async def start_run(self):
            scenario.starts += 1
            if scenario.timeout:
                raise TimeoutError("unknown start result")
            self.crsRunRecordId = scenario.remote_id
            if scenario.start_time:
                self.recordStartTime = scenario.start_time
                return True, "fake success response"
            return False, "fake terminal response"

    async def get_version(**kwargs):
        return "3.6.7"

    async def login(*args):
        return "test-token"

    monkeypatch.setattr(tasks, "SessionLocal", sessions)
    monkeypatch.setattr(tasks, "business_now", lambda: scenario.now)
    monkeypatch.setattr(tasks, "YunCore", Cloud)
    monkeypatch.setattr(tasks, "_login_run_user", login)
    monkeypatch.setattr(tasks, "ACTIVE_RUNNING_TASKS", {})
    monkeypatch.setattr(tasks, "_AUTOMATIC_SCHEDULE_STATUSES", {})
    monkeypatch.setattr(version, "get_latest_app_version", get_version)

    with sessions() as db:
        db.add(models.SystemConfig(id=1, yun_app_edition="3.6.7"))
        user = models.User(username="profile", school_id="school", yun_username="account", daily_run_limit=1)
        db.add(user)
        db.flush()
        first = models.Schedule(user_id=user.id, target_time="06:45", is_active=True, custom_periods=[
            {"name": "First window", "start": "06:05", "end": "07:30", "trigger_time": "06:45", "target": 6},
        ])
        later = models.Schedule(user_id=user.id, target_time="19:15", is_active=True, custom_periods=[
            {"name": "Later window", "start": "18:45", "end": "20:55", "trigger_time": "19:15", "target": 6},
        ])
        db.add_all([first, later])
        db.flush()
        scenario.account, scenario.user_id = account_key(user), user.id
        scenario.first_id, scenario.later_id = first.id, later.id
        db.commit()

    def run(schedule_id, automatic=True):
        context = AutomaticStart(scenario.account, scenario.now) if automatic else None
        asyncio.run(tasks.run_job_for_user(scenario.user_id, schedule_id, automatic=context))

    scenario.run = run
    scenario.sessions = sessions
    yield scenario
    engine.dispose()


def test_existing_cloud_qualification_stops_auto_but_manual_stream_starts(runner):
    runner.history = (True, [{"id": "app", "startTime": "2026-11-24 06:30:00", "qualified": 1}])
    runner.run(runner.first_id)
    assert runner.starts == 0
    with runner.sessions() as db:
        assert confirmed_count(db, runner.account, runner.now.date()) == 1

    def testing_db():
        with runner.sessions() as db:
            yield db

    app = FastAPI()
    app.include_router(schedules.router)
    app.dependency_overrides[database.get_db] = testing_db
    app.dependency_overrides[check_admin] = lambda: True
    with TestClient(app) as client:
        response = client.get("/api/runs/execute_stream", params={"schedule_id": runner.first_id, "auto_start": True})
    assert response.status_code == 200
    assert runner.starts == 1
    assert runner.reads == [runner.now.date()]
    assert not tasks.ACTIVE_RUNNING_TASKS


def test_failed_cloud_lookup_does_not_start(runner):
    runner.history = (False, "service unavailable")
    runner.run(runner.first_id)
    assert runner.starts == 0
    assert tasks.automatic_waiting_status(runner.first_id, runner.now.date()) == "pending"
    with runner.sessions() as db:
        assert get_day(db, runner.account, runner.now.date()) is None


def test_unknown_start_blocks_later_slot_and_expires_next_business_day(runner):
    runner.timeout = True
    runner.run(runner.first_id)
    assert runner.starts == 1
    with runner.sessions() as db:
        assert get_day(db, runner.account, runner.now.date()).state == "pending"

    runner.now = runner.now.replace(hour=19, minute=15)
    runner.run(runner.later_id)
    assert runner.starts == 1

    runner.now = (runner.now + timedelta(days=1)).replace(hour=6, minute=45)
    runner.run(runner.first_id)
    assert runner.starts == 2


def test_verified_unqualified_start_allows_the_later_slot(runner):
    runner.remote_id = "first"
    runner.run(runner.first_id)
    assert runner.starts == 1

    runner.now = runner.now.replace(hour=19, minute=15)
    runner.history = (True, [{
        "id": "first", "startTime": "2026-11-24 06:45:00",
        "endTime": "2026-11-24 07:00:00", "qualifiedStatus": "不合格",
    }])
    runner.remote_id = "second"
    runner.run(runner.later_id)
    assert runner.starts == 2
    with runner.sessions() as db:
        row = get_day(db, runner.account, runner.now.date())
        assert row.state == "pending"
        assert row.record_id == "second"


def test_cloud_start_after_midnight_holds_original_slot_without_continuing(runner):
    runner.now = runner.now.replace(hour=23, minute=59)
    runner.remote_id = "midnight"
    runner.start_time = "2026-11-25 00:00:01"
    with runner.sessions() as db:
        schedule = db.get(models.Schedule, runner.first_id)
        schedule.custom_periods = None
        schedule.target_time = "23:59"
        db.commit()

    runner.run(runner.first_id)
    assert runner.starts == 1
    with runner.sessions() as db:
        row = get_day(db, runner.account, runner.now.date())
        assert row.state == "pending"
        assert row.record_id == "midnight"
        assert "实际起跑日期" in db.query(models.RunLog).one().message


def test_due_task_waits_for_later_task_with_larger_deficit(runner, monkeypatch):
    jobs = []
    monkeypatch.setattr(tasks.scheduler, "add_job", lambda *args, **kwargs: jobs.append((args, kwargs)))
    runner.history = (True, [{"id": "previous", "startTime": "2026-11-23 06:45:00", "qualified": True, "effectiveNum": 1}])

    tasks.scan_and_run_schedules()
    (callback,), scheduled = jobs.pop()
    asyncio.run(callback(*scheduled["args"]))
    assert not jobs
    assert tasks.automatic_waiting_status(runner.first_id, runner.now.date()) == "waiting"

    runner.now = runner.now.replace(hour=19, minute=15)
    tasks.scan_and_run_schedules()
    (callback,), scheduled = jobs.pop()
    asyncio.run(callback(*scheduled["args"]))
    (callback, trigger), scheduled = jobs.pop()
    assert trigger == "date"
    assert callback is tasks.run_job_for_user
    assert scheduled["args"] == [runner.user_id, runner.later_id]
    assert scheduled["kwargs"]["automatic"].slot == runner.now
    assert tasks.automatic_waiting_status(runner.first_id, runner.now.date()) is None


def test_custom_task_waits_for_its_other_trigger_with_larger_deficit(runner, monkeypatch):
    periods = [
        {"name": "上课前", "start": "06:00", "end": "07:05", "trigger_time": "06:45", "target": 2},
        {"name": "午休", "start": "11:30", "end": "13:30", "trigger_time": "12:15", "target": 5},
    ]
    with runner.sessions() as db:
        schedule = db.get(models.Schedule, runner.first_id)
        schedule.custom_periods = periods
        db.get(models.Schedule, runner.later_id).is_active = False
        db.commit()

    jobs = []
    monkeypatch.setattr(tasks.scheduler, "add_job", lambda *args, **kwargs: jobs.append((args, kwargs)))
    runner.history = (True, [{"id": "earlier", "startTime": "2026-11-23 12:01:00", "qualified": 1, "effectiveNum": 1}])
    tasks.scan_and_run_schedules()
    (callback,), scheduled = jobs.pop()
    asyncio.run(callback(*scheduled["args"]))
    assert not jobs
    assert tasks.automatic_waiting_status(runner.first_id, runner.now.date()) == "waiting"

    runner.now = runner.now.replace(hour=12, minute=15)
    tasks.scan_and_run_schedules()
    (callback,), scheduled = jobs.pop()
    asyncio.run(callback(*scheduled["args"]))
    (callback, trigger), scheduled = jobs.pop()
    assert trigger == "date"
    assert callback is tasks.run_job_for_user
    assert scheduled["args"] == [runner.user_id, runner.first_id]
    asyncio.run(callback(*scheduled["args"], **scheduled["kwargs"]))
    assert runner.starts == 1

    tasks.add_log(runner.user_id, "Success", "first period met", runner.first_id, term_effective_minutes={"06:45": 2})
    with runner.sessions() as db:
        assert db.get(models.Schedule, runner.first_id).is_active
    tasks.add_log(
        runner.user_id, "Success", "all periods met", runner.first_id,
        term_effective_minutes={"06:45": 2, "12:15": 5},
    )
    with runner.sessions() as db:
        assert db.get(models.Schedule, runner.first_id).last_run_status == "已达标"
        assert not db.get(models.Schedule, runner.first_id).is_active


@pytest.mark.parametrize(("window_start", "window_end"), [("23:00", "01:00"), ("00:00", "23:59")])
def test_late_custom_window_delay_stays_on_trigger_business_date(runner, monkeypatch, window_start, window_end):
    runner.now = runner.now.replace(hour=23, minute=55)
    with runner.sessions() as db:
        schedule = db.get(models.Schedule, runner.first_id)
        schedule.random_delay_minutes = 20
        schedule.custom_periods = [
            {"name": "晚间任务", "start": window_start, "end": window_end, "trigger_time": "23:55", "target": 10},
        ]
        db.commit()

    jobs = []
    monkeypatch.setattr(tasks.scheduler, "add_job", lambda *args, **kwargs: jobs.append((args, kwargs)))
    monkeypatch.setattr(tasks.random, "randint", lambda _minimum, maximum: maximum)
    asyncio.run(tasks.evaluate_automatic_schedules(runner.user_id, AutomaticStart(runner.account, runner.now)))
    assert jobs[0][1]["run_date"] == runner.now.replace(minute=59, second=59)


def test_unlimited_plain_tasks_both_run_without_history_lookup(runner, monkeypatch):
    with runner.sessions() as db:
        db.get(models.User, runner.user_id).daily_run_limit = 0
        first = db.get(models.Schedule, runner.first_id)
        later = db.get(models.Schedule, runner.later_id)
        first.custom_periods = later.custom_periods = None
        later.target_time = first.target_time
        db.commit()

    jobs = []
    monkeypatch.setattr(tasks.scheduler, "add_job", lambda *args, **kwargs: jobs.append((args, kwargs)))
    runner.history = (False, "unavailable")
    tasks.scan_and_run_schedules()
    assert len(jobs) == 2
    for _ in range(2):
        (evaluate,), options = jobs.pop(0)
        asyncio.run(evaluate(*options["args"]))
    assert len(jobs) == 2
    for (run, _trigger), options in jobs:
        asyncio.run(run(*options["args"], **options["kwargs"]))
    assert runner.starts == 2
    assert runner.reads == []
    with runner.sessions() as db:
        assert get_day(db, runner.account, runner.now.date()) is None


def test_two_record_limit_counts_cloud_ids_once_and_stops_third_start(runner):
    with runner.sessions() as db:
        db.get(models.User, runner.user_id).daily_run_limit = 2
        for schedule_id in (runner.first_id, runner.later_id):
            db.get(models.Schedule, schedule_id).custom_periods = None
        noon = models.Schedule(user_id=runner.user_id, target_time="12:00", is_active=True)
        db.add(noon)
        db.flush()
        noon_id = noon.id
        db.commit()

    runner.remote_id = "first"
    runner.run(runner.first_id)
    assert runner.starts == 1

    first = {"id": "first", "startTime": "2026-11-24 06:45:00", "qualified": 1}
    runner.history = (True, [first, first.copy()])
    runner.now = runner.now.replace(hour=12, minute=0)
    runner.remote_id = "second"
    runner.run(noon_id)
    assert runner.starts == 2
    with runner.sessions() as db:
        assert confirmed_count(db, runner.account, runner.now.date()) == 1

    second = {"id": "second", "startTime": "2026-11-24 12:00:00", "qualified": 1}
    runner.history = (True, [first, second])
    runner.now = runner.now.replace(hour=19, minute=15)
    runner.run(runner.later_id)
    assert runner.starts == 2
    with runner.sessions() as db:
        assert confirmed_count(db, runner.account, runner.now.date()) == 2
