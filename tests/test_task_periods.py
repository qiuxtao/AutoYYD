from dataclasses import asdict
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from core.task_periods import parse_task_periods, period_counts, qualified_minute_counts
from web import database, models


def period(name="晨间活动", start="06:15", end="08:00", trigger_time="07:00", target=10):
    return dict(name=name, start=start, end=end, trigger_time=trigger_time, target=target)


def test_period_order_and_inclusive_overnight_window():
    early = period()
    overnight = period("跨夜活动", "23:10", "00:45", "00:15", 5)
    parsed = parse_task_periods([early, overnight])

    assert [asdict(item) for item in parsed] == [early, overnight]
    assert parsed[0].contains("06:15") and parsed[0].contains("08:00")
    assert parsed[1].contains("23:10") and parsed[1].contains("00:45")
    assert not parsed[1].contains("00:46") and not parsed[1].contains("23:09")
    beijing = timezone(timedelta(hours=8))
    prior_day = datetime(2026, 11, 24, 23, 30, tzinfo=beijing)
    end_day = datetime(2026, 11, 25, 0, 30, tzinfo=beijing)
    close = datetime(2026, 11, 25, 0, 45, tzinfo=beijing)
    assert parsed[1].closing_at(prior_day) == parsed[1].closing_at(end_day) == close
    assert parse_task_periods(None) == parse_task_periods([]) == ()


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({}, "列表"),
        ([None], "格式无效"),
        ([period(name=" ")], "必须填写名称"),
        ([period(name="Morning"), period(" morning ", "15:00", "16:00", "15:30")], "名称重复"),
        ([period(start="6:15")], "HH:MM"),
        ([period(end="24:00")], "HH:MM"),
        ([period(trigger_time=None)], "HH:MM"),
        ([period(trigger_time="08:01")], "触发时间必须在时段内"),
        ([period(target=-1)], "非负整数"),
        ([period(target=True)], "非负整数"),
        ([period(), period("午间活动", "08:00", "11:00", "08:01")], "重叠"),
        ([period("跨夜活动", "23:10", "00:45", "00:15"), period("凌晨活动", "00:00", "01:00", "00:46")], "重叠"),
    ],
)
def test_custom_period_validation(values, message):
    with pytest.raises(ValueError, match=message):
        parse_task_periods(values)


def test_qualified_minutes_are_beijing_based_and_deduplicated():
    periods = parse_task_periods([period(), period("跨夜活动", "23:10", "00:45", "00:15", 5)])
    records = [
        {"id": 10, "recordStartTime": "2026-11-24T22:15:07Z", "qualified": True},
        {"id": "10", "recordStartTime": "2026-11-25 06:15:07", "qualified": True},
        {"id": 11, "recordStartTime": "2026-11-25 00:40:00", "recordEndTime": "06:30:00", "isQualified": 1},
        {"id": 12, "recordEndTime": "08:00:00", "qualifiedStatus": "合格"},
        {"id": 13, "recordStartTime": "2026-11-25 07:00:00", "qualified": 0},
        {"id": 14, "recordStartTime": "2026-11-25", "qualified": 1},
        {"id": 15, "recordStartTime": "2026-11-25 04:00:00", "qualified": 1},
    ]

    counts = qualified_minute_counts(records)

    assert counts == {"06:15": 1, "00:40": 1, "08:00": 1, "04:00": 1}
    assert period_counts(periods, counts) == [2, 1]
    assert period_counts(periods, None) == [0, 0]


def test_nullable_task_period_and_term_minute_columns_migrate_existing_database(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    monkeypatch.setattr(database, "engine", engine)
    models.Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE schedules DROP COLUMN custom_periods"))
        connection.execute(text("ALTER TABLE users DROP COLUMN term_qualified_minutes"))
        connection.execute(text("INSERT INTO users (id, username) VALUES (1, 'legacy')"))
        connection.execute(text("INSERT INTO schedules (id, user_id, target_time) VALUES (1, 1, '07:00')"))

    database.ensure_schema_compatibility()
    database.ensure_schema_compatibility()

    with Session(engine) as session:
        user = session.get(models.User, 1)
        schedule = session.get(models.Schedule, 1)
        assert user.term_qualified_minutes is None
        assert schedule.custom_periods == [period("全天", "00:00", "23:59", "07:00", 0)]
        assert schedule.target_time == "07:00"
        user.term_qualified_minutes = {"07:00": 2}
        schedule.custom_periods = [period()]
        session.commit()

    with Session(engine) as session:
        assert session.get(models.User, 1).term_qualified_minutes == {"07:00": 2}
        assert session.get(models.Schedule, 1).custom_periods == [period()]
