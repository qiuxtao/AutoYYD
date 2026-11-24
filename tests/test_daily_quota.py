from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier, Event

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from core.yun import YunCore
from jobs.daily_quota import (
    account_bindings,
    account_daily_limit,
    account_key,
    claim_day,
    confirmed_count,
    confirmed_counts_for_day,
    daily_limits_by_account,
    get_day,
    mark_pending,
    mark_qualified,
    release_day,
    store_record_id,
    sync_qualified_records,
)
from web import database
from web.models import Base, User


ACCOUNT = ("100", "student001")
DAY = date(2026, 11, 24)


@pytest.fixture
def quota_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'daily_quota.db'}")
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


def test_concurrent_plans_share_one_claim_per_cloud_account_and_day(quota_db):
    local_users = (
        User(username="alias1", school_id="100", yun_username="student001"),
        User(username="alias2", school_id=" 100", yun_username="student001 "),
    )
    open_session = sessionmaker(quota_db)
    ready = Barrier(len(local_users))

    def claim(index):
        with open_session() as db:
            ready.wait(timeout=10)
            return claim_day(db, account_key(local_users[index]), DAY, index + 1)

    with ThreadPoolExecutor(max_workers=len(local_users)) as workers:
        owners = [owner for owner in workers.map(claim, range(len(local_users))) if owner]

    assert len(owners) == 1
    with open_session() as db:
        assert get_day(db, ACCOUNT, DAY).owner_token == owners[0]
        assert claim_day(db, ACCOUNT, DAY + timedelta(days=1), 1)
        assert claim_day(db, ("200", ACCOUNT[1]), DAY, 1)


def test_pending_survives_restart_until_matching_record_is_resolved(quota_db):
    with sessionmaker(quota_db)() as db:
        owner = claim_day(db, ACCOUNT, DAY, 1)
        assert store_record_id(db, ACCOUNT, DAY, owner, "cloud-1")
        assert mark_pending(db, ACCOUNT, DAY, owner)

    quota_db.dispose()
    with sessionmaker(quota_db)() as db:
        day = get_day(db, ACCOUNT, DAY)
        assert (day.state, day.record_id) == ("pending", "cloud-1")
        assert claim_day(db, ACCOUNT, DAY, 2) is None
        assert not release_day(db, ACCOUNT, DAY, owner)
        assert not release_day(db, ACCOUNT, DAY, owner, record_id="other-record")
        assert release_day(db, ACCOUNT, DAY, owner, record_id="cloud-1")
        next_owner = claim_day(db, ACCOUNT, DAY, 2)
        assert next_owner and next_owner != owner
        assert not mark_pending(db, ACCOUNT, DAY, owner)
        assert release_day(db, ACCOUNT, DAY, next_owner)


def test_confirmed_qualification_cannot_be_released_by_an_old_worker(quota_db):
    with sessionmaker(quota_db)() as db:
        owner = claim_day(db, ACCOUNT, DAY, 1)
        assert store_record_id(db, ACCOUNT, DAY, owner, "cloud-1")
        assert not store_record_id(db, ACCOUNT, DAY, owner, "cloud-2")
        mark_qualified(db, ACCOUNT, DAY)

        assert not mark_pending(db, ACCOUNT, DAY, owner)
        assert not release_day(db, ACCOUNT, DAY, owner, record_id="cloud-1")
        assert get_day(db, ACCOUNT, DAY).state == "qualified"
        assert claim_day(db, ACCOUNT, DAY, 2) is None

        next_day = DAY + timedelta(days=1)
        mark_qualified(db, ACCOUNT, next_day)
        assert get_day(db, ACCOUNT, next_day).state == "qualified"
        assert claim_day(db, ACCOUNT, next_day, 1) is None


def test_account_limit_uses_strictest_positive_normalized_alias(quota_db):
    with sessionmaker(quota_db)() as db:
        db.add_all([
            User(username="alias1", school_id="100", yun_username="student001"),
            User(username="alias2", school_id="100\u3000", yun_username="student001 ", daily_run_limit=3),
            User(username="alias3", school_id="100", yun_username="\tstudent001", daily_run_limit=2),
            User(username="other-school", school_id="200", yun_username="student001", daily_run_limit=1),
        ])
        db.commit()

        assert account_daily_limit(db, ACCOUNT) == 2
        assert account_daily_limit(db, ("100", "unknown")) == 0
        assert daily_limits_by_account(db) == {ACCOUNT: 2, ("200", "student001"): 1}
        assert {user.username for user in account_bindings(db, ACCOUNT)} == {"alias1", "alias2", "alias3"}


def test_existing_users_get_unlimited_by_default(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy_users.db'}")
    try:
        Base.metadata.create_all(engine, tables=[table for table in Base.metadata.sorted_tables if table is not User.__table__])
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE users (id INTEGER PRIMARY KEY)")
            connection.exec_driver_sql("INSERT INTO users (id) VALUES (1)")
        monkeypatch.setattr(database, "engine", engine)
        database.ensure_schema_compatibility()
        database.ensure_schema_compatibility()

        with engine.connect() as connection:
            assert connection.scalar(text("SELECT daily_run_limit FROM users WHERE id = 1")) == 0
    finally:
        engine.dispose()


def test_distinct_positive_ids_extend_legacy_floor_without_double_counting(quota_db):
    open_session = sessionmaker(quota_db)
    with open_session() as db:
        mark_qualified(db, ACCOUNT, DAY)
        assert confirmed_count(db, ACCOUNT, DAY) == 1
        assert sync_qualified_records(db, ACCOUNT, DAY, ["cloud-1", "cloud-1"]) == 1
        owner = claim_day(db, ACCOUNT, DAY, 2, limit=2)
        assert owner
        assert claim_day(db, ACCOUNT, DAY, 3, limit=2) is None
        assert store_record_id(db, ACCOUNT, DAY, owner, "cloud-2")
        assert sync_qualified_records(db, ACCOUNT, DAY, ["cloud-2"]) == 2
        assert get_day(db, ACCOUNT, DAY).owner_token == owner
        assert release_day(db, ACCOUNT, DAY, owner, record_id="cloud-2")

    quota_db.dispose()
    with open_session() as db:
        assert confirmed_counts_for_day(db, DAY) == {ACCOUNT: 2}
        assert sync_qualified_records(db, ACCOUNT, DAY, ["cloud-1"]) == 2
        assert claim_day(db, ACCOUNT, DAY, 3, limit=2) is None
        assert claim_day(db, ACCOUNT, DAY + timedelta(days=1), 3, limit=2)


def test_legacy_floor_survives_release_even_without_matching_history_id(quota_db):
    with sessionmaker(quota_db)() as db:
        mark_qualified(db, ACCOUNT, DAY)
        owner = claim_day(db, ACCOUNT, DAY, 2, limit=2)
        assert owner
        assert release_day(db, ACCOUNT, DAY, owner)
        assert get_day(db, ACCOUNT, DAY) is None
        assert confirmed_count(db, ACCOUNT, DAY) == 1
        assert claim_day(db, ACCOUNT, DAY, 3, limit=1) is None


def test_claim_rechecks_persisted_count_after_another_process_fills_limit(quota_db):
    open_session = sessionmaker(quota_db)
    has_stale_count = Event()
    limit_is_full = Event()

    def claim_with_stale_poll():
        with open_session() as db:
            assert confirmed_count(db, ACCOUNT, DAY) == 1
            has_stale_count.set()
            assert limit_is_full.wait(timeout=10)
            return claim_day(db, ACCOUNT, DAY, 3, limit=2)

    with open_session() as db:
        assert sync_qualified_records(db, ACCOUNT, DAY, ["cloud-1"]) == 1

    with ThreadPoolExecutor(max_workers=1) as workers:
        stale_worker = workers.submit(claim_with_stale_poll)
        try:
            assert has_stale_count.wait(timeout=10)
            with open_session() as db:
                owner = claim_day(db, ACCOUNT, DAY, 2, limit=2)
                assert owner
                assert store_record_id(db, ACCOUNT, DAY, owner, "cloud-2")
                assert sync_qualified_records(db, ACCOUNT, DAY, ["cloud-2"]) == 2
                assert release_day(db, ACCOUNT, DAY, owner, record_id="cloud-2")
        finally:
            limit_is_full.set()
        assert stale_worker.result(timeout=10) is None


def test_daily_history_requires_unique_record_ids_and_detects_ambiguous_results():
    started_today = {"recordStartTime": f"{DAY} 06:40:00"}
    first = {**started_today, "id": 101, "qualified": 1}
    second = {**started_today, "id": 102, "qualified": 1}
    uncertain = {**started_today, "id": 103, "qualified": 0}
    missing_id = {**started_today, "qualified": 1}
    contradictory = {**started_today, "id": 101, "qualifiedStatus": "不合格"}

    assert YunCore.daily_qualified_record_ids([first, first, second], DAY) == ({"101", "102"}, False)
    assert YunCore.daily_qualified_record_ids([first, uncertain, missing_id], DAY) == ({"101"}, True)
    assert YunCore.daily_qualified_record_ids([first, contradictory], DAY) == (set(), True)
