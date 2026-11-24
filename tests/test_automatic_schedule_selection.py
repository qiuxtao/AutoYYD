from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from jobs.automatic_schedules import (
    account_schedules,
    reconcile_automatic_day,
    schedule_slots,
    select_automatic_schedule,
)


def selected_schedule(schedules, records, tick, now):
    slot = select_automatic_schedule(schedules, records, tick, now)
    return slot.schedule if slot else None
from jobs.daily_quota import SHANGHAI_TZ, account_key, claim_day, get_day, mark_pending, store_record_id
from web.models import Base, Schedule, User


def _beijing(hour, minute, day=24):
    return SHANGHAI_TZ.localize(datetime(2026, 11, day, hour, minute))


DAY = _beijing(0, 0).date()
ACCOUNT = ("100", "student001")


def _plan(schedule_id, time, period="auto", *, target=0, active=True, days="1,2,3,4,5,6,7"):
    return Schedule(
        id=schedule_id, target_time=time, run_period=period,
        target_run_count=target, is_active=active, run_days=days,
    )


def _qualified_history(morning, night):
    times = ["06:42"] * morning + ["19:12"] * night
    return [
        {"recordStartTime": f"{DAY - timedelta(days=index)} {time}:00", "qualified": 1}
        for index, time in enumerate(times, start=1)
    ]


@pytest.fixture
def quota_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'schedule_selection.db'}")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            yield db
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("time", "period", "active", "days", "valid"),
    [
        ("06:30", "morning", True, "1, 2", True),
        ("07:50", "morning", True, "", True),
        ("20:30", "night", True, "2", True),
        ("07:51", "morning", True, "2", False),
        ("18:59", "night", True, "2", False),
        ("06:45", "morning", False, "2", False),
        ("06:45", "morning", True, "1,3", False),
        ("6:45", "morning", True, "2", False),
        ("24:00", "any", True, "2", False),
    ],
)
def test_schedule_slot_checks_weekday_enabled_and_window(time, period, active, days, valid):
    schedule = _plan(1, time, period, active=active, days=days)
    slots = schedule_slots(schedule, _beijing(8, 22))
    slot = slots[0].time if slots else None
    if valid:
        assert slot.date() == DAY
        assert slot.strftime("%H:%M") == time
    else:
        assert slot is None


def test_night_with_larger_remaining_goal_wins_over_due_morning_or_any_plan():
    morning = _plan(1, "06:45")
    any_time = _plan(2, "06:45", "any")
    night = _plan(3, "19:15")
    tick = _beijing(6, 45)

    assert selected_schedule([morning, any_time, night], _qualified_history(24, 18), tick, tick) is night


def test_choose_later_existing_plan_when_morning_is_missed():
    morning = _plan(1, "06:45")
    unavailable_night = _plan(2, "19:10", "night", days="1")
    night = _plan(3, "19:15")
    schedules = [morning, unavailable_night, night]
    records = _qualified_history(5, 15)
    morning_tick = _beijing(6, 45)
    night_tick = _beijing(19, 15)

    assert selected_schedule(schedules, records, morning_tick, morning_tick) is morning
    assert selected_schedule(schedules, records, morning_tick, _beijing(7, 51)) is night
    assert selected_schedule(schedules, records, night_tick, night_tick) is night


def test_remaining_goals_default_and_cap_then_tie_by_time_and_id():
    first_morning = _plan(1, "06:45")
    second_morning = _plan(2, "06:45", target=40)
    night = _plan(3, "19:15", target=10)
    tick = _beijing(6, 45)
    schedules = [night, second_morning, first_morning]

    assert selected_schedule(schedules, _qualified_history(29, 8), tick, tick) is night
    assert selected_schedule(schedules, _qualified_history(28, 8), tick, tick) is first_morning


def test_any_plan_is_fallback_until_its_configured_total_is_met():
    morning = _plan(1, "06:45")
    any_time = _plan(2, "06:45", "any", target=31)
    tick = _beijing(6, 45)
    schedules = [morning, any_time]

    assert selected_schedule(schedules, _qualified_history(29, 0), tick, tick) is morning
    assert selected_schedule(schedules, _qualified_history(30, 0), tick, tick) is any_time
    assert selected_schedule(schedules, _qualified_history(30, 1), tick, tick) is None


def test_stale_slot_cannot_execute_after_beijing_midnight():
    plan = _plan(1, "23:59", "any")
    tick = _beijing(23, 59)

    assert selected_schedule([plan], [], tick, tick) is plan
    assert selected_schedule([plan], [], tick, _beijing(0, 0, day=25)) is None


def test_cloud_qualification_persists_for_all_aliases_of_an_account(quota_db):
    users = [
        User(username="alias1", school_id="100", yun_username="student001"),
        User(username="alias2", school_id=" 100", yun_username="student001 "),
        User(username="other-school", school_id="101", yun_username="student001"),
    ]
    for index, user in enumerate(users, start=1):
        user.schedules = [_plan(index, "06:45")]
    quota_db.add_all(users)
    quota_db.commit()

    assert {schedule.id for schedule in account_schedules(quota_db, ACCOUNT)} == {1, 2}
    cloud_record = {"id": 111, "recordStartTime": f"{DAY} 06:45:00", "qualified": 1}
    assert reconcile_automatic_day(quota_db, account_key(users[0]), DAY, [cloud_record]) == "qualified"
    assert reconcile_automatic_day(quota_db, account_key(users[1]), DAY, []) == "qualified"
    assert claim_day(quota_db, account_key(users[1]), DAY, 2) is None
    assert reconcile_automatic_day(quota_db, account_key(users[2]), DAY, []) == "clear"


def test_unknown_start_remains_pending_even_when_cloud_history_is_empty(quota_db):
    owner = claim_day(quota_db, ACCOUNT, DAY, 1)
    assert mark_pending(quota_db, ACCOUNT, DAY, owner)

    assert reconcile_automatic_day(quota_db, ACCOUNT, DAY, None) == "pending"
    assert reconcile_automatic_day(quota_db, ACCOUNT, DAY, []) == "pending"
    assert get_day(quota_db, ACCOUNT, DAY).owner_token == owner
    assert claim_day(quota_db, ACCOUNT, DAY, 2) is None
    assert reconcile_automatic_day(quota_db, ACCOUNT, DAY + timedelta(days=1), []) == "clear"


def test_matching_final_nonqualification_releases_prior_attempt_for_later_plan(quota_db):
    owner = claim_day(quota_db, ACCOUNT, DAY, 1)
    assert store_record_id(quota_db, ACCOUNT, DAY, owner, "cloud-1")
    assert mark_pending(quota_db, ACCOUNT, DAY, owner)
    pending = {"id": "cloud-1", "recordStartTime": f"{DAY} 06:45:00", "qualified": 0}
    assert reconcile_automatic_day(quota_db, ACCOUNT, DAY, [pending]) == "pending"

    unrelated = {**pending, "id": "cloud-2", "qualifiedStatus": "不合格"}
    assert reconcile_automatic_day(quota_db, ACCOUNT, DAY, [unrelated]) == "pending"

    final_record = {**pending, "qualifiedStatus": "不合格"}
    assert reconcile_automatic_day(quota_db, ACCOUNT, DAY, [final_record], active_owners={owner}) == "running"
    assert reconcile_automatic_day(quota_db, ACCOUNT, DAY, [final_record]) == "clear"
    assert get_day(quota_db, ACCOUNT, DAY) is None
    assert claim_day(quota_db, ACCOUNT, DAY, 2)


def test_recovery_requires_end_evidence_while_owner_is_still_marked_running(quota_db):
    owner = claim_day(quota_db, ACCOUNT, DAY, 1)
    assert store_record_id(quota_db, ACCOUNT, DAY, owner, "cloud-1")
    record = {"id": "cloud-1", "recordStartTime": f"{DAY} 06:45:00", "qualifiedStatus": "不合格"}
    assert reconcile_automatic_day(quota_db, ACCOUNT, DAY, [record]) == "pending"
    record["recordEndTime"] = f"{DAY} 07:00:00"
    assert reconcile_automatic_day(quota_db, ACCOUNT, DAY, [record]) == "clear"
