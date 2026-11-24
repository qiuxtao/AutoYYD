from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select

from core.cloud_accounts import ACCOUNT_WHITESPACE
from core.task_periods import TaskPeriod, parse_task_periods, period_counts, qualified_minute_counts
from core.yun import RUN_END_FIELDS, YunCore
from jobs.daily_quota import account_key, get_day, release_day, sync_qualified_records
from web.models import Schedule, User


@dataclass(frozen=True)
class AutomaticStart:
    account: tuple[str, str]
    slot: datetime
    schedule_id: int | None = None


@dataclass(frozen=True)
class ScheduleSlot:
    schedule: Schedule
    time: datetime
    custom_period: TaskPeriod | None = None

    def is_open(self, now: datetime) -> bool:
        return self.custom_period is None or self.custom_period.contains(now.strftime("%H:%M"))


def schedule_slots(schedule: Schedule, day: datetime) -> tuple[ScheduleSlot, ...]:
    if not schedule.is_active:
        return ()
    allowed_days = {part.strip() for part in (schedule.run_days or "").split(",")} - {""}
    if allowed_days and str(day.isoweekday()) not in allowed_days:
        return ()
    try:
        custom_periods = parse_task_periods(schedule.custom_periods)
    except ValueError:
        return ()
    if custom_periods:
        return tuple(
            ScheduleSlot(schedule, day.replace(
                hour=int(period.trigger_time[:2]), minute=int(period.trigger_time[3:]), second=0, microsecond=0,
            ), period)
            for period in custom_periods
        )

    try:
        time = datetime.strptime(schedule.target_time, "%H:%M").time()
    except (TypeError, ValueError):
        return ()
    if time.strftime("%H:%M") != schedule.target_time:
        return ()
    return (ScheduleSlot(schedule, day.replace(hour=time.hour, minute=time.minute, second=0, microsecond=0)),)


def schedule_slot_at(schedule: Schedule, tick: datetime) -> ScheduleSlot | None:
    return next((slot for slot in schedule_slots(schedule, tick) if slot.time == tick), None)


def account_schedules(db, account: tuple[str, str]) -> list[Schedule]:
    school_id, username = account
    rows = db.execute(select(Schedule, User).join(User, Schedule.user_id == User.id).where(
        Schedule.is_active.is_(True),
        func.trim(User.school_id, ACCOUNT_WHITESPACE) == school_id,
        func.trim(User.yun_username, ACCOUNT_WHITESPACE) == username,
    ))
    return [schedule for schedule, user in rows if account_key(user) == account]


def schedule_needs_history(schedule: Schedule, tick: datetime) -> bool:
    return any(
        (slot.custom_period.target if slot.custom_period else (schedule.target_run_count or 0)) > 0
        for slot in schedule_slots(schedule, tick)
    )


def select_automatic_schedule(schedules, records, tick: datetime, now: datetime) -> ScheduleSlot | None:
    if tick.date() != now.date():
        return None
    qualified_runs = YunCore.summarize_term_runs(records)["raw_qualified_runs"]
    minute_counts = None
    current_minute = now.replace(second=0, microsecond=0)
    candidates = []
    for schedule in schedules:
        slots = schedule_slots(schedule, tick)
        custom_periods = [slot.custom_period for slot in slots if slot.custom_period and slot.custom_period.target > 0]
        if custom_periods and minute_counts is None:
            minute_counts = qualified_minute_counts(records)
        custom_progress = dict(zip(custom_periods, period_counts(custom_periods, minute_counts or {})))
        for slot in slots:
            if slot.time < tick or tick < slot.time < current_minute:
                continue
            if slot.time == tick and not slot.is_open(now):
                continue

            if slot.custom_period:
                target = slot.custom_period.target
                completed = custom_progress.get(slot.custom_period, 0)
            else:
                target = schedule.target_run_count or 0
                completed = qualified_runs
            remaining = target - completed if target > 0 else 0
            if target > 0 and remaining <= 0:
                continue
            candidates.append((-remaining, slot.time, schedule.id, slot))

    return min(candidates)[-1] if candidates else None


def reconcile_automatic_day(db, account, day, records, active_owners=(), *, limit=1) -> str:
    qualified_ids, uncertain = YunCore.daily_qualified_record_ids(records, day)
    count = sync_qualified_records(db, account, day, qualified_ids)
    claimed = get_day(db, account, day)
    if claimed and claimed.state == "qualified":
        claimed = None
    if isinstance(records, list) and claimed and claimed.record_id and claimed.owner_token not in active_owners:
        matches = [record for record in records if YunCore.run_record_id(record) == claimed.record_id]
        final_nonqualification = matches and all(YunCore.record_qualification(record) == "unqualified" for record in matches)
        # 其他进程仍可能正在执行，只有带明确结束日期的记录才能解除运行中的占位。
        has_ended = claimed.state == "pending" or all(
            any(YunCore.beijing_record_date(record.get(field)) for field in RUN_END_FIELDS)
            for record in matches
        )
        if claimed.record_id in qualified_ids or (final_nonqualification and has_ended):
            if release_day(db, account, day, claimed.owner_token, record_id=claimed.record_id):
                claimed = None
    if count >= limit:
        return "qualified"
    if claimed and claimed.owner_token in active_owners:
        return "running"
    if uncertain or claimed or count > len(qualified_ids):
        return "pending"
    return "clear"
