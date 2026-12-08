from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core import version
from core.auth import AuthManager
from core.yun import YunCore
from web import models
from web.database import get_db
from web.dependencies import check_admin
from web.routers import yun_history


CURRENT = {"value": "current", "key": "当前学期", "sjd": "2026.09.01-2026.12.31"}


@pytest.fixture
def history_api(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'history.sqlite3'}")
    sessions = sessionmaker(bind=engine)
    models.Base.metadata.create_all(engine)
    with sessions.begin() as db:
        db.add(models.User(id=1, username="history-user", current_effective_runs=3))
        db.add(models.SystemConfig(id=1, yun_app_edition="test"))

    def get_test_db():
        with sessions() as db:
            yield db

    app = FastAPI()
    app.include_router(yun_history.router)
    app.dependency_overrides[get_db] = get_test_db
    app.dependency_overrides[check_admin] = lambda: True
    monkeypatch.setattr(version, "get_latest_app_version", AsyncMock(return_value="test"))
    monkeypatch.setattr(yun_history, "business_now", lambda: datetime(2026, 11, 24))
    with TestClient(app) as client:
        yield client, sessions
    engine.dispose()


@pytest.mark.parametrize("official_effective", [1, 2, None])
def test_current_history_uses_official_count_and_keeps_row_qualification(history_api, monkeypatch, official_effective):
    client, sessions = history_api
    runs = [
        {"id": "1", "isQualified": 1, "effectiveNum": 1, "recordStartTime": "2026-11-24 06:15:00"},
        {"id": "2", "isQualified": 1, "recordStartTime": "2026-11-24 19:15:00"},
        {"isQualified": 1, "recordStartTime": "2026-11-24 20:15:00"},
        {"id": "4", "isQualified": 1, "effectiveNum": None, "recordStartTime": "2026-11-24 21:15:00"},
    ]
    monkeypatch.setattr(YunCore, "get_term_history", AsyncMock(return_value=(True, runs)))
    monkeypatch.setattr(YunCore, "get_terms", AsyncMock(return_value=(True, [CURRENT])))
    official = AsyncMock(return_value=official_effective)
    monkeypatch.setattr(YunCore, "get_current_effective_runs", official)

    response = client.get("/api/users/1/history_by_term", params={
        "term_value": "current", "token": "mock", "is_current": 1,
    })

    payload = response.json()
    resolved_missing = 0 if official_effective == 1 else None
    assert payload["is_current"] is True
    assert payload["summary"] == {"total_runs": 4, "raw_qualified_runs": 4, "effective_runs": official_effective}
    assert [record["effective_runs"] for record in payload["data"]] == [1, resolved_missing, resolved_missing, 0]
    assert all(record["qualification_state"] == "qualified" for record in payload["data"])
    assert "effective_runs" not in runs[0]
    official.assert_awaited_once()
    with sessions() as db:
        user = db.get(models.User, 1)
        assert user.current_effective_runs == official_effective
        assert user.current_qualified_runs == 4
        assert user.current_term_name == CURRENT["key"]
        assert user.term_effective_minutes == ({"06:15": 1} if official_effective == 1 else None)
        assert user.term_qualified_minutes == {"06:15": 1, "19:15": 1, "20:15": 1, "21:15": 1}


@pytest.mark.parametrize(("second_fields", "expected"), [({"effectiveNum": None}, 1), ({}, None)])
def test_historical_term_uses_its_own_records_only(history_api, monkeypatch, second_fields, expected):
    client, sessions = history_api
    runs = [
        {"id": "1", "isQualified": 1, "effectiveNum": 1},
        {"id": "2", "isQualified": 1, **second_fields},
    ]
    monkeypatch.setattr(YunCore, "get_term_history", AsyncMock(return_value=(True, runs)))
    terms = AsyncMock()
    monkeypatch.setattr(YunCore, "get_terms", terms)
    official = AsyncMock()
    monkeypatch.setattr(YunCore, "get_current_effective_runs", official)

    response = client.get("/api/users/1/history_by_term", params={"term_value": "old", "token": "mock"})

    payload = response.json()
    assert payload["summary"] == {"total_runs": 2, "raw_qualified_runs": 2, "effective_runs": expected}
    assert payload["data"][1]["effective_runs"] == (None if expected is None else 0)
    assert payload["is_current"] is False
    terms.assert_not_awaited()
    official.assert_not_awaited()
    with sessions() as db:
        assert db.get(models.User, 1).current_effective_runs == 3


@pytest.mark.parametrize("term_response", [(True, [CURRENT]), (False, "读取学期失败")])
def test_unverified_current_flag_does_not_use_home_or_update_cache(history_api, monkeypatch, term_response):
    client, sessions = history_api
    history = AsyncMock(return_value=(True, [{"id": "1", "isQualified": 1, "effectiveNum": 1}]))
    official = AsyncMock(return_value=9)
    monkeypatch.setattr(YunCore, "get_terms", AsyncMock(return_value=term_response))
    monkeypatch.setattr(YunCore, "get_term_history", history)
    monkeypatch.setattr(YunCore, "get_current_effective_runs", official)

    payload = client.get("/api/users/1/history_by_term", params={
        "term_value": "old", "token": "mock", "is_current": 1,
    }).json()

    assert payload["is_current"] is False
    assert payload["summary"]["effective_runs"] == 1
    official.assert_not_awaited()
    history.assert_awaited_once_with("old")
    with sessions() as db:
        assert db.get(models.User, 1).current_effective_runs == 3


@pytest.mark.parametrize("has_current", [True, False])
def test_term_picker_does_not_treat_first_unmatched_term_as_current(history_api, monkeypatch, has_current):
    client, _ = history_api
    terms = [{"value": "future", "sjd": "2027.01.01-2027.07.30"}]
    if has_current:
        terms.append(CURRENT)
    monkeypatch.setattr(AuthManager, "login", AsyncMock(return_value={"token": "mock"}))
    monkeypatch.setattr(YunCore, "get_terms", AsyncMock(return_value=(True, terms)))

    payload = client.get("/api/users/1/terms").json()

    assert payload["data"] == terms
    assert payload["current_term_value"] == ("current" if has_current else None)
