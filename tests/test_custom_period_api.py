import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core import version
from core.yun import YunCore
from jobs import tasks
from jobs.daily_quota import business_now, sync_qualified_records
from web import models
from web.database import get_db
from web.dependencies import check_admin
from web.routers import schedules, yun_history


NOON = {"name": "午间", "start": "12:00", "end": "13:00", "trigger_time": "12:15", "target": 3}
LATE = {"name": "跨夜", "start": "22:00", "end": "01:00", "trigger_time": "22:30", "target": 5}


@pytest.fixture
def custom_api(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'custom_periods.db'}")
    models.Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions.begin() as db:
        db.add(models.User(id=1, username="第一人"))
        db.add(models.User(id=2, username="第二人"))

    def get_test_db():
        with sessions() as db:
            yield db

    app = FastAPI()
    app.include_router(schedules.router)
    app.include_router(yun_history.router)
    app.dependency_overrides[get_db] = get_test_db
    app.dependency_overrides[check_admin] = lambda: True
    with TestClient(app) as client:
        yield client, sessions
    engine.dispose()


def _create_task(client, rules, **fields):
    return client.post("/schedules/add", data={
        "group_name": "自定义任务",
        "route_type": "route",
        "user_ids": ["1", "2"],
        "custom_periods": json.dumps(rules),
        **fields,
    }, follow_redirects=False)


def test_custom_rules_and_history_progress_are_shared_only_within_task(custom_api, monkeypatch):
    client, sessions = custom_api
    assert _create_task(client, [LATE, NOON]).status_code == 303
    assert _create_task(client, [{**NOON, "name": "午休后", "start": "12:35", "trigger_time": "12:45"}]).status_code == 303

    before_sync = client.get("/api/schedules").json()["data"]
    assert len(before_sync) == 4
    assert all(row["custom_period_progress"] is None for row in before_sync)

    async def get_test_version(**kwargs):
        return "test-version"

    async def get_test_history(self, term_value):
        return True, [
            {"id": "1", "startTime": "2026-11-20 12:15:00", "qualified": 1},
            {"id": "2", "startTime": "2026-11-21 00:15:00", "qualified": 1},
            {"id": "3", "startTime": "2026-11-22 12:45:00", "qualifiedStatus": "不合格"},
        ]

    with sessions.begin() as db:
        db.add(models.SystemConfig(id=1, yun_app_edition="3.6.7"))
    monkeypatch.setattr(version, "get_latest_app_version", get_test_version)
    monkeypatch.setattr(YunCore, "get_term_history", get_test_history)
    response = client.get("/api/users/1/history_by_term", params={
        "term_value": "term", "token": "mock", "is_current": 1,
    })
    assert response.json()["success"]

    results = client.get("/api/schedules").json()["data"]
    user_rows = [row for row in results if row["user_id"] == 1]
    assert user_rows[0]["custom_periods"] == [LATE, NOON]
    assert user_rows[0]["target_time"] == "12:15"
    assert user_rows[0]["target_run_count"] == 0
    assert user_rows[0]["custom_period_progress"] == [1, 1]
    assert user_rows[1]["custom_period_progress"] == [0]
    assert all(row["custom_period_progress"] is None for row in results if row["user_id"] == 2)


def test_edit_reactivates_achieved_task_only_when_rule_needs_more_runs(custom_api):
    client, sessions = custom_api
    assert _create_task(client, [NOON]).status_code == 303
    with sessions.begin() as db:
        first, second = db.query(models.Schedule).order_by(models.Schedule.user_id).all()
        group_id = first.group_id
        first.is_active = second.is_active = False
        first.last_run_status = "已达标"
        first.user.term_qualified_minutes = {"12:15": 3}

    settings = {"group_id": group_id, "route_type": "route", "user_ids": ["1", "2"]}
    unchanged = client.post("/schedules/edit", data={**settings, "custom_periods": json.dumps([NOON])}, follow_redirects=False)
    assert unchanged.status_code == 303
    assert not any(row["is_active"] for row in client.get("/api/schedules").json()["data"])

    changed = client.post("/schedules/edit", data={
        **settings, "custom_periods": json.dumps([{**NOON, "target": 4}]),
    }, follow_redirects=False)
    assert changed.status_code == 303
    rows = {row["user_id"]: row for row in client.get("/api/schedules").json()["data"]}
    assert rows[1]["is_active"]
    assert rows[1]["custom_period_progress"] == [3]
    assert not rows[2]["is_active"]


def test_invalid_rules_are_rejected_before_writing_any_schedule(custom_api):
    client, _ = custom_api
    overlapping = {**NOON, "name": "午后", "start": "12:45", "trigger_time": "12:55"}
    response = _create_task(client, [NOON, overlapping])
    assert response.status_code == 422
    assert "时段重叠" in response.json()["detail"]
    assert _create_task(client, [{**NOON, "trigger_time": None}]).status_code == 422
    assert _create_task(client, []).status_code == 422
    assert client.get("/api/schedules").json()["data"] == []


def test_legacy_single_time_requests_save_as_an_all_day_period(custom_api):
    client, _ = custom_api
    assert _create_task(client, None, target_time="06:45", target_run_count=41).status_code == 303
    rows = client.get("/api/schedules").json()["data"]
    assert len(rows) == 2
    for row in rows:
        assert row["target_time"] == "06:45"
        assert row["target_run_count"] == 41
        assert row["custom_periods"] == [{
            "name": "全天", "start": "00:00", "end": "23:59", "trigger_time": "06:45", "target": 41,
        }]

    edited = client.post("/schedules/edit", data={
        "group_id": rows[0]["group_id"],
        "route_type": "route",
        "user_ids": ["1", "2"],
        "target_time": "19:15",
        "target_run_count": "27",
    }, follow_redirects=False)
    assert edited.status_code == 303
    updated_rows = client.get("/api/schedules").json()["data"]
    for row in updated_rows:
        assert row["target_time"] == "19:15"
        assert row["target_run_count"] == 27
        assert row["custom_periods"] == [{
            **rows[0]["custom_periods"][0], "trigger_time": "19:15", "target": 27,
        }]


def test_schedule_list_exposes_only_custom_period_rules(custom_api):
    client, _ = custom_api
    assert _create_task(client, [NOON]).status_code == 303
    row = client.get("/api/schedules").json()["data"][0]
    assert row["custom_periods"] == [NOON]
    assert row["target_time"] == NOON["trigger_time"]
    assert row["target_run_count"] == NOON["target"]
    assert {"run_period", "raw_run_period", "legacy_period_window", "editable_periods"}.isdisjoint(row)


def test_saving_valid_period_repairs_previously_disabled_invalid_schedule(custom_api):
    client, sessions = custom_api
    assert _create_task(client, None, target_time="11:45", target_run_count=7).status_code == 303
    with sessions.begin() as db:
        repair, paused = db.query(models.Schedule).order_by(models.Schedule.user_id).all()
        group_id = repair.group_id
        repair.custom_periods = paused.custom_periods = None
        repair.is_active = paused.is_active = False
        repair.last_run_status = "配置待修复"

    rows = client.get("/api/schedules").json()["data"]
    assert all(row["target_time"] == "11:45" and row["target_run_count"] == 7 for row in rows)

    response = client.post("/schedules/edit", data={
        "group_id": group_id, "route_type": "route", "user_ids": ["1", "2"],
        "custom_periods": json.dumps([NOON]),
    }, follow_redirects=False)
    assert response.status_code == 303

    repaired = {row["user_id"]: row for row in client.get("/api/schedules").json()["data"]}
    assert repaired[1]["is_active"] and repaired[1]["last_run_status"] == "Pending"
    assert repaired[1]["custom_periods"] == [NOON]
    assert not repaired[2]["is_active"]


def test_removed_manual_route_and_supported_trigger(custom_api, monkeypatch):
    client, _ = custom_api
    assert client.post("/schedules/run", data={"user_id": "1", "group_id": "old"}).status_code == 404
    assert _create_task(client, [NOON]).status_code == 303
    job_calls = []
    monkeypatch.setattr(tasks.scheduler, "add_job", lambda *args, **kwargs: job_calls.append((args, kwargs)))
    row = client.get("/api/schedules").json()["data"][0]
    response = client.post("/runs/manual_trigger", data={"schedule_id": str(row["id"])}, follow_redirects=False)
    assert response.status_code == 303
    assert job_calls == [((tasks.run_job_for_user,), {"args": [row["user_id"], row["id"]], "misfire_grace_time": 300})]


def test_daily_status_uses_account_limit_and_distinct_confirmed_count(custom_api):
    client, sessions = custom_api
    today = business_now().date()
    account = ("school", "account")
    with sessions.begin() as db:
        for user, limit in zip(db.query(models.User).order_by(models.User.id).all(), [2, 4]):
            user.school_id, user.yun_username = account
            user.daily_run_limit = limit
    with sessions() as db:
        sync_qualified_records(db, account, today, ["first", "first"])
    assert _create_task(client, None, target_time="12:15").status_code == 303

    rows = client.get("/api/schedules").json()["data"]
    assert all(row["daily_run_limit"] == 2 for row in rows)
    assert all(row["daily_qualified_count"] == 1 and row["auto_status"] is None for row in rows)

    with sessions() as db:
        sync_qualified_records(db, account, today, ["second"])
    rows = client.get("/api/schedules").json()["data"]
    assert all(row["daily_qualified_count"] == 2 and row["auto_status"] == "qualified" for row in rows)

    with sessions.begin() as db:
        db.query(models.User).update({models.User.daily_run_limit: 0})
    rows = client.get("/api/schedules").json()["data"]
    assert all(row["daily_run_limit"] == 0 and row["auto_status"] is None for row in rows)
