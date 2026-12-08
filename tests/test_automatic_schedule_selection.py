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


from jobs.daily_quota import SHANGHAI_TZ, account_key, claim_day, get_day, mark_pending, store_record_id
from web.models import Base, Schedule, User


def selected_schedule(schedules, records, tick, now, *, total=None):
    slot, _ = select_automatic_schedule(schedules, records, tick, now, current_effective_runs=total)
    return slot.schedule if slot else None

def _beijing(hour, minute, day=24):
    return SHANGHAI_TZ.localize(datetime(2026, 11, day, hour, minute))


DAY = _beijing(0, 0).date()
ACCOUNT = ("100", "student001")


def _plan(schedule_id, time, window=None, *, target=0, active=True, days="1,2,3,4,5,6,7"):
    periods = None
    if window:
        start, end = window
        periods = [{"name": f"Window {schedule_id}", "start": start, "end": end, "trigger_time": time, "target": target}]
    return Schedule(
        id=schedule_id, target_time=time, custom_periods=periods,
        target_run_count=target, is_active=active, run_days=days,
    )


FIRST_WINDOW = ("09:30", "10:50")
LATER_WINDOW = ("13:00", "14:30")


def _qualified_history(first, later):
    times = ["09:42"] * first + ["13:12"] * later
    return [
        {"recordStartTime": f"{DAY - timedelta(days=index)} {time}:00", "qualified": 1, "effectiveNum": 1}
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
    ("time", "window", "active", "days", "valid"),
    [
        ("09:30", FIRST_WINDOW, True, "1, 2", True),
        ("10:50", FIRST_WINDOW, True, "", True),
        ("14:30", LATER_WINDOW, True, "2", True),
        ("10:51", FIRST_WINDOW, True, "2", False),
        ("12:59", LATER_WINDOW, True, "2", False),
        ("09:45", FIRST_WINDOW, False, "2", False),
        ("09:45", FIRST_WINDOW, True, "1,3", False),
        ("9:45", FIRST_WINDOW, True, "2", False),
        ("24:00", None, True, "2", False),
    ],
)
def test_schedule_slot_checks_weekday_enabled_and_window(time, window, active, days, valid):
    schedule = _plan(1, time, window, active=active, days=days)
    slots = schedule_slots(schedule, _beijing(8, 22))
    slot = slots[0].time if slots else None
    if valid:
        assert slot.date() == DAY
        assert slot.strftime("%H:%M") == time
    else:
        assert slot is None


@pytest.mark.parametrize("clock", ["06:45", "19:15"])
def test_schedule_without_window_uses_unrestricted_slot(clock):
    (slot,) = schedule_slots(_plan(1, clock), _beijing(8, 22))
    assert slot.custom_period is None
    assert slot.time.strftime("%H:%M") == clock


def test_later_window_with_larger_remaining_goal_wins():
    first = _plan(1, "09:45", FIRST_WINDOW, target=30)
    unrestricted = _plan(2, "09:45")
    later = _plan(3, "13:15", LATER_WINDOW, target=30)
    tick = _beijing(9, 45)

    assert selected_schedule([first, unrestricted, later], _qualified_history(24, 18), tick, tick) is later


def test_choose_later_existing_plan_when_first_window_is_missed():
    first = _plan(1, "09:45", FIRST_WINDOW, target=30)
    unavailable = _plan(2, "13:10", LATER_WINDOW, target=40, days="1")
    later = _plan(3, "13:15", LATER_WINDOW, target=30)
    schedules = [first, unavailable, later]
    records = _qualified_history(5, 15)
    first_tick = _beijing(9, 45)
    later_tick = _beijing(13, 15)

    assert selected_schedule(schedules, records, first_tick, first_tick) is first
    assert selected_schedule(schedules, records, first_tick, _beijing(10, 51)) is later
    assert selected_schedule(schedules, records, later_tick, later_tick) is later


def test_configured_goals_above_thirty_are_used_and_ties_follow_time_and_id():
    first = _plan(1, "09:45", FIRST_WINDOW, target=40)
    same_time = _plan(2, "09:45", FIRST_WINDOW, target=40)
    later = _plan(3, "13:15", LATER_WINDOW, target=10)
    tick = _beijing(9, 45)
    schedules = [later, same_time, first]

    assert selected_schedule(schedules, _qualified_history(39, 8), tick, tick) is later
    assert selected_schedule(schedules, _qualified_history(38, 8), tick, tick) is first


def test_unrestricted_goal_uses_official_count_and_waits_when_unavailable():
    unrestricted = _plan(2, "09:45", target=33)
    tick = _beijing(9, 45)
    records = _qualified_history(34, 0)

    assert selected_schedule([unrestricted], records, tick, tick, total=32) is unrestricted
    assert selected_schedule([unrestricted], records, tick, tick, total=33) is None
    assert select_automatic_schedule([unrestricted], records, tick, tick) == (None, {2})


def test_window_goal_counts_credited_runs_and_waits_on_missing_effective_field():
    plan = _plan(1, "09:45", FIRST_WINDOW, target=2)
    tick = _beijing(9, 45)
    records = _qualified_history(1, 0)
    records.append({"recordEndTime": f"{DAY} 09:45:00", "qualified": True, "effectiveNum": None})
    assert selected_schedule([plan], records, tick, tick) is plan

    records[-1].pop("effectiveNum")
    assert select_automatic_schedule([plan], records, tick, tick) == (None, {1})
    assert selected_schedule([plan], records, tick, tick, total=1) is plan


def test_stale_slot_cannot_execute_after_beijing_midnight():
    plan = _plan(1, "23:59")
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
