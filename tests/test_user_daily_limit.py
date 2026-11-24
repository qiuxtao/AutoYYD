from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from web.database import get_db
from web.dependencies import check_admin
from web.models import Base, User
from web.routers import users as users_router


@pytest.fixture
def user_api(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'users.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)

    def get_test_db():
        with sessions() as db:
            yield db

    monkeypatch.setattr(users_router, "_validate_yun_sync", AsyncMock(return_value=True))
    monkeypatch.setattr(users_router.schools, "load_schools_cache", AsyncMock())
    monkeypatch.setattr(users_router.schools, "GLOBAL_SCHOOLS_CACHE", [
        {"schoolId": "100", "schoolName": "学校一", "schoolUrl": "https://one.invalid/"},
        {"schoolId": "200", "schoolName": "学校二", "schoolUrl": "https://two.invalid/"},
    ])
    app = FastAPI()
    app.include_router(users_router.router)
    app.dependency_overrides[get_db] = get_test_db
    app.dependency_overrides[check_admin] = lambda: True
    with TestClient(app) as client:
        yield client, sessions
    engine.dispose()


def user_form(username="local", yun_username="cloud", school_id="100", **changes):
    return {"username": username, "yun_username": yun_username, "school_id": school_id, **changes}


def add_user(client, sessions, **changes):
    form_data = user_form(yun_password="test-password", **changes)
    response = client.post("/users/add", data=form_data)
    assert response.status_code == 200
    assert response.json()["success"]
    with sessions() as db:
        return db.scalar(select(User.id).where(User.username == form_data["username"]))


def user_limits(client, user_id):
    response = client.get(f"/api/users/{user_id}")
    assert response.status_code == 200
    data = response.json()
    return data["daily_run_limit"], data["effective_daily_run_limit"]


def test_daily_limit_defaults_to_unlimited_and_supports_explicit_create_limit(user_api):
    client, sessions = user_api
    unlimited_id = add_user(client, sessions)
    limited_id = add_user(client, sessions, username="limited", yun_username="limited-cloud", daily_run_limit=3)

    assert user_limits(client, unlimited_id) == (0, 0)
    assert user_limits(client, limited_id) == (3, 3)


def test_edit_updates_limit_with_zero_and_keeps_value_when_omitted(user_api):
    client, sessions = user_api
    user_id = add_user(client, sessions)

    for changes, expected in [({"daily_run_limit": 4}, 4), ({}, 4), ({"daily_run_limit": 0}, 0)]:
        response = client.post("/users/edit", data=user_form(user_id=user_id, **changes))
        assert response.status_code == 200
        assert response.json()["success"]
        assert user_limits(client, user_id) == (expected, expected)


def test_add_and_edit_reject_negative_limit_without_mutations(user_api):
    client, sessions = user_api
    user_id = add_user(client, sessions, daily_run_limit=2)
    negative = {"daily_run_limit": -1}

    create = client.post("/users/add", data=user_form(username="bad", yun_password="test-password", **negative))
    update = client.post("/users/edit", data=user_form(user_id=user_id, username="bad", **negative))

    assert create.status_code == update.status_code == 422
    assert user_limits(client, user_id) == (2, 2)
    with sessions() as db:
        assert db.scalars(select(User.username)).all() == ["local"]


def test_cloud_aliases_report_strictest_positive_daily_limit(user_api):
    client, sessions = user_api
    unlimited_id = add_user(client, sessions, username="unlimited", daily_run_limit=0)
    limit_four_id = add_user(client, sessions, username="four", yun_username=" cloud ", daily_run_limit=4)
    limit_two_id = add_user(client, sessions, username="two", daily_run_limit=2)
    other_school_id = add_user(client, sessions, username="other-school", school_id="200", daily_run_limit=1)

    assert user_limits(client, unlimited_id) == (0, 2)
    assert user_limits(client, limit_four_id) == (4, 2)
    assert user_limits(client, limit_two_id) == (2, 2)
    assert user_limits(client, other_school_id) == (1, 1)


@pytest.mark.parametrize("changes", [{"school_id": "200"}, {"yun_username": "other-cloud"}])
def test_progress_cache_clears_on_cloud_identity_change(user_api, changes):
    client, sessions = user_api
    user_id = add_user(client, sessions, daily_run_limit=2)
    timestamp = datetime(2026, 11, 24, 7, 0)
    progress = {
        "term_qualified_minutes": {"06:40": 1},
        "term_runs_updated_at": timestamp,
        "current_term_name": "学期",
        "current_qualified_runs": 10,
        "current_total_runs": 13,
        "term_sync_status": "failed",
        "term_sync_error": "旧账号的同步错误",
    }
    with sessions() as db:
        user = db.get(User, user_id)
        for field, value in progress.items():
            setattr(user, field, value)
        db.commit()

    response = client.post("/users/edit", data=user_form(user_id=user_id, username="renamed"))
    assert response.status_code == 200 and response.json()["success"]
    with sessions() as db:
        user = db.get(User, user_id)
        assert {field: getattr(user, field) for field in progress} == progress

    response = client.post("/users/edit", data=user_form(user_id=user_id, username="renamed", **changes))
    assert response.status_code == 200 and response.json()["success"]
    with sessions() as db:
        user = db.get(User, user_id)
        assert user.term_qualified_minutes is None
        assert user.term_runs_updated_at is None
        assert user.current_term_name == ""
        assert (user.current_qualified_runs, user.current_total_runs) == (0, 0)
        assert user.term_sync_status == "pending" and user.term_sync_error == ""
    assert user_limits(client, user_id) == (2, 2)
