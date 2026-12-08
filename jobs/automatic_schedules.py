from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select

from core.cloud_accounts import ACCOUNT_WHITESPACE
from core.task_periods import TaskPeriod, effective_minute_counts, effective_period_counts, parse_task_periods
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

    @property
    def target(self) -> int:
        return self.custom_period.target if self.custom_period else (self.schedule.target_run_count or 0)

    @property
    def uses_official_total(self) -> bool:
        return self.custom_period is None or self.custom_period.covers_full_day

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


def schedule_progress_sources(schedules, tick: datetime) -> tuple[bool, bool]:
    totals = {slot.uses_official_total for schedule in schedules for slot in schedule_slots(schedule, tick) if slot.target > 0}
    return False in totals, True in totals


def select_automatic_schedule(
    schedules, records, tick: datetime, now: datetime, *, current_effective_runs: int | None = None,
) -> tuple[ScheduleSlot | None, set[int]]:
    if tick.date() != now.date():
        return None, set()
    minute_counts = effective_minute_counts(records, official_total=current_effective_runs)
    current_minute = now.replace(second=0, microsecond=0)
    candidates = []
    pending = set()
    for schedule in schedules:
        slots = schedule_slots(schedule, tick)
        periods = tuple(slot.custom_period for slot in slots if slot.custom_period and slot.target > 0)
        progress = dict(zip(periods, effective_period_counts(periods, minute_counts, current_effective_runs)))
        for slot in slots:
            if slot.time < tick or tick < slot.time < current_minute:
                continue
            if slot.time == tick and not slot.is_open(now):
                continue

            remaining = 0
            if slot.target > 0:
                completed = progress[slot.custom_period] if slot.custom_period else current_effective_runs
                if completed is None:
                    if slot.time == tick:
                        pending.add(schedule.id)
                    continue
                remaining = slot.target - completed
                if remaining <= 0:
                    continue
            candidates.append((-remaining, slot.time, schedule.id, slot))

    return (min(candidates)[-1] if candidates else None), pending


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
