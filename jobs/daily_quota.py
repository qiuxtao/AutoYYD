from collections.abc import Iterable
from datetime import date, datetime
from string import whitespace
from uuid import uuid4

import pytz
from sqlalchemy import delete, func, literal, select, union_all, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from web.models import DailyAutoRun, DailyQualifiedRun, User

SHANGHAI_TZ = pytz.timezone("Asia/Shanghai")
ACCOUNT_WHITESPACE = whitespace + "\u3000"


def business_now() -> datetime:
    return datetime.now(SHANGHAI_TZ)


def account_key(user: User) -> tuple[str, str]:
    return (user.school_id or "").strip(ACCOUNT_WHITESPACE), (user.yun_username or "").strip(ACCOUNT_WHITESPACE)


def _normalized_account_columns():
    return (
        func.trim(func.coalesce(User.school_id, ""), ACCOUNT_WHITESPACE),
        func.trim(func.coalesce(User.yun_username, ""), ACCOUNT_WHITESPACE),
    )


def account_bindings(db: Session, account: tuple[str, str]) -> list[User]:
    school_id, username = _normalized_account_columns()
    return list(db.scalars(select(User).where(school_id == account[0], username == account[1])))


def account_daily_limit(db: Session, account: tuple[str, str]) -> int:
    school_id, username = _normalized_account_columns()
    return db.scalar(select(func.min(User.daily_run_limit)).where(
        school_id == account[0], username == account[1], User.daily_run_limit > 0,
    )) or 0


def daily_limits_by_account(db: Session) -> dict[tuple[str, str], int]:
    school_id, username = _normalized_account_columns()
    rows = db.execute(select(school_id, username, func.min(User.daily_run_limit)).where(
        User.daily_run_limit > 0,
    ).group_by(school_id, username))
    return {(school, account): limit for school, account, limit in rows}


def _day_key(account: tuple[str, str], day: date) -> dict:
    school_id, yun_username = account
    return dict(school_id=school_id, yun_username=yun_username, business_date=day)


def get_day(db: Session, account: tuple[str, str], day: date) -> DailyAutoRun | None:
    statement = select(DailyAutoRun).filter_by(**_day_key(account, day))
    return db.scalar(statement.execution_options(populate_existing=True))


def _qualified_counts(day: date, account: tuple[str, str] | None = None):
    key = _day_key(account, day) if account is not None else {"business_date": day}
    records = union_all(
        select(DailyQualifiedRun.school_id, DailyQualifiedRun.yun_username, DailyQualifiedRun.record_id)
        .filter_by(**key),
        select(DailyAutoRun.school_id, DailyAutoRun.yun_username, literal(""))
        .filter_by(**key, state="qualified"),
    ).subquery()
    # 旧表的合格状态只有次数下限，避免和后来已知的云端记录 ID 重复相加。
    count = func.max(
        func.count(func.nullif(records.c.record_id, "")),
        func.max(records.c.record_id == ""),
    )
    return select(records.c.school_id, records.c.yun_username, count).group_by(
        records.c.school_id, records.c.yun_username,
    )


def confirmed_counts_for_day(db: Session, day: date) -> dict[tuple[str, str], int]:
    return {(school, username): count for school, username, count in db.execute(_qualified_counts(day))}


def confirmed_count(db: Session, account: tuple[str, str], day: date) -> int:
    row = db.execute(_qualified_counts(day, account)).one_or_none()
    return row[2] if row else 0


def sync_qualified_records(
    db: Session, account: tuple[str, str], day: date, record_ids: Iterable[str]
) -> int:
    key = _day_key(account, day)
    rows = [dict(key, record_id=record_id) for record_id in set(record_ids) if record_id]
    if rows:
        db.execute(insert(DailyQualifiedRun).on_conflict_do_nothing(), rows)
        db.commit()
    return confirmed_count(db, account, day)


def claim_day(
    db: Session, account: tuple[str, str], day: date, schedule_id: int, *, limit: int = 1
) -> str | None:
    if limit <= 0:
        return None

    key = _day_key(account, day)
    legacy = select(
        DailyAutoRun.school_id, DailyAutoRun.yun_username, DailyAutoRun.business_date, literal(""),
    ).filter_by(**key, state="qualified")
    # 先执行写语句，让 SQLite 在整个计数和占位事务期间持有写锁。
    db.execute(insert(DailyQualifiedRun).from_select((*key, "record_id"), legacy).on_conflict_do_nothing())
    if confirmed_count(db, account, day) >= limit:
        db.commit()
        return None

    owner = uuid4().hex
    values = dict(state="running", owner_token=owner, schedule_id=schedule_id, record_id=None)
    statement = insert(DailyAutoRun).values(**key, **values).on_conflict_do_update(
        index_elements=list(key), set_=values, where=DailyAutoRun.state == "qualified",
    )
    inserted = db.execute(statement).rowcount == 1
    db.commit()
    return owner if inserted else None


def mark_qualified(db: Session, account: tuple[str, str], day: date) -> None:
    statement = insert(DailyAutoRun).values(**_day_key(account, day), state="qualified")
    db.execute(statement.on_conflict_do_update(
        index_elements=["school_id", "yun_username", "business_date"],
        set_={"state": "qualified", "owner_token": None},
    ))
    db.commit()


def store_record_id(
    db: Session, account: tuple[str, str], day: date, owner: str, record_id: str
) -> bool:
    statement = update(DailyAutoRun).filter_by(
        **_day_key(account, day), owner_token=owner, state="running"
    ).where(
        DailyAutoRun.record_id.is_(None) | (DailyAutoRun.record_id == record_id)
    ).values(record_id=record_id)
    updated = db.execute(statement).rowcount == 1
    db.commit()
    return updated


def mark_pending(db: Session, account: tuple[str, str], day: date, owner: str) -> bool:
    statement = update(DailyAutoRun).filter_by(
        **_day_key(account, day), owner_token=owner, state="running"
    ).values(state="pending")
    updated = db.execute(statement).rowcount == 1
    db.commit()
    return updated


def release_day(
    db: Session, account: tuple[str, str], day: date, owner: str, *, record_id: str | None = None
) -> bool:
    """释放明确未发起的占位，或释放已核实为最终不合格的云端记录占位。"""
    statement = delete(DailyAutoRun).filter_by(
        **_day_key(account, day), owner_token=owner, record_id=record_id
    ).where(DailyAutoRun.state.in_(("running", "pending")))
    deleted = db.execute(statement).rowcount == 1
    db.commit()
    return deleted
