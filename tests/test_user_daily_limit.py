from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from web import database
from web.database import get_db
from web.dependencies import check_admin
from web.models import Base, SystemConfig, User
from web.routers import pages
from web.routers import users as users_router


@pytest.fixture
def user_api(tmp_path, monkeypatch, request):
    engine = create_engine(f"sqlite:///{tmp_path / 'users.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)

    if getattr(request, "param", None) == "legacy_bindings":
        with sessions.begin() as db:
            db.add_all([
                User(username="unlimited", school_id="100", yun_username="cloud", yun_password="password"),
                User(username="four", school_id="100", yun_username=" cloud ", yun_password="password", daily_run_limit=4),
                User(username="two", school_id="100", yun_username="cloud", yun_password="password", daily_run_limit=2),
            ])
    monkeypatch.setattr(database, "engine", engine)
    database.ensure_schema_compatibility()
    if getattr(request, "param", None) == "legacy_bindings":
        with sessions.begin() as db:
            db.add(SystemConfig(id=1, yun_app_edition="3.6.7"))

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
    app.include_router(pages.router)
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


@pytest.mark.parametrize("user_api", ["legacy_bindings"], indirect=True)
def test_existing_aliases_can_be_edited_and_keep_sharing_daily_limit(user_api):
    client, sessions = user_api
    other_school_id = add_user(client, sessions, username="other-school", school_id="200", daily_run_limit=1)
    with sessions() as db:
        ids = dict(db.execute(select(User.username, User.id)).all())

    assert user_limits(client, ids["unlimited"]) == (0, 2)
    assert user_limits(client, ids["four"]) == (4, 2)
    assert user_limits(client, ids["two"]) == (2, 2)
    assert user_limits(client, other_school_id) == (1, 1)
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert dashboard.text.count('class="badge badge-error">重复绑定</span>') == 3

    response = client.post("/users/edit", data=user_form(user_id=ids["four"], username="renamed", daily_run_limit=1))
    assert response.json()["success"]
    assert user_limits(client, ids["unlimited"]) == (0, 1)

    response = client.post("/users/add", data=user_form(username="third", yun_password="password"))
    assert response.json()["success"] is False
    assert "unlimited" in response.json()["message"]


def test_duplicate_create_and_rebind_are_rejected_before_cloud_login(user_api):
    client, sessions = user_api
    first_id = add_user(client, sessions, username="existing", school_id=" \t100\u3000", yun_username="\u3000007 ")
    other_id = add_user(client, sessions, username="other", yun_username="7")
    users_router._validate_yun_sync.reset_mock()

    binding = {"school_id": "100\t", "yun_username": "\u3000007"}
    create = client.post("/users/add", data=user_form(username="different", yun_password="password", **binding))
    update = client.post("/users/edit", data=user_form(user_id=other_id, username="other", **binding))
    for response in (create, update):
        assert response.json()["success"] is False
        assert "existing" in response.json()["message"]
    users_router._validate_yun_sync.assert_not_awaited()

    with sessions() as db:
        first = db.get(User, first_id)
        assert (first.school_id, first.yun_username) == ("100", "007")
        assert db.get(User, other_id).yun_username == "7"

    add_user(client, sessions, username="other-school", school_id="200", yun_username="007")
    add_user(client, sessions, username="mixed", yun_username="Cloud")
    add_user(client, sessions, username="lower", yun_username="cloud")


@pytest.mark.parametrize("changes", [{"school_id": " \u3000 "}, {"yun_username": "\u3000\t"}])
def test_blank_cloud_identity_is_rejected(user_api, changes):
    client, sessions = user_api
    user_id = add_user(client, sessions)
    users_router._validate_yun_sync.reset_mock()

    create = client.post("/users/add", data=user_form(username="different", yun_password="password", **changes))
    update = client.post("/users/edit", data=user_form(user_id=user_id, **changes))
    assert create.json()["success"] is update.json()["success"] is False
    users_router._validate_yun_sync.assert_not_awaited()


@pytest.mark.parametrize("endpoint", ["add", "edit"])
def test_binding_created_during_cloud_validation_returns_duplicate_warning(user_api, endpoint):
    client, sessions = user_api
    user_id = add_user(client, sessions, yun_username="original")

    async def competing_save(*args):
        with sessions.begin() as db:
            db.add(User(username="winning-profile", school_id="100", yun_username="cloud"))
        return True

    users_router._validate_yun_sync.side_effect = competing_save
    data = user_form(username="losing-profile", yun_password="password")
    if endpoint == "edit":
        data["user_id"] = user_id
    response = client.post(f"/users/{endpoint}", data=data)

    assert response.json()["success"] is False
    assert "winning-profile" in response.json()["message"]
    with sessions() as db:
        assert db.get(User, user_id).yun_username == "original"
        assert db.scalars(select(User.username).order_by(User.id)).all() == ["local", "winning-profile"]


@pytest.mark.parametrize("changes", [{"school_id": "200"}, {"yun_username": "other-cloud"}])
def test_progress_cache_clears_on_cloud_identity_change(user_api, changes):
    client, sessions = user_api
    user_id = add_user(client, sessions, daily_run_limit=2)
    timestamp = datetime(2026, 11, 24, 7, 0)
    progress = {
        "term_qualified_minutes": {"06:40": 1},
        "term_effective_minutes": {"07:15": 1},
        "term_runs_updated_at": timestamp,
        "current_term_name": "学期",
        "current_qualified_runs": 10,
        "current_effective_runs": 8,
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
        assert user.term_effective_minutes is None
        assert user.current_effective_runs is None
        assert user.term_runs_updated_at is None
        assert user.current_term_name == ""
        assert (user.current_qualified_runs, user.current_total_runs) == (0, 0)
        assert user.term_sync_status == "pending" and user.term_sync_error == ""
    assert user_limits(client, user_id) == (2, 2)
