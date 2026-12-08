from dataclasses import dataclass
from datetime import datetime, time, timedelta
import re


_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_CLOCK_WITH_SECONDS = re.compile(r"[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?")
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T].+")
_MINUTES_PER_DAY = 24 * 60


def _minute(clock: str) -> int:
    return int(clock[:2]) * 60 + int(clock[3:])


@dataclass(frozen=True)
class TaskPeriod:
    name: str
    start: str
    end: str
    trigger_time: str
    target: int

    @property
    def covers_full_day(self) -> bool:
        return (_minute(self.end) - _minute(self.start)) % _MINUTES_PER_DAY == _MINUTES_PER_DAY - 1

    def contains(self, clock: str) -> bool:
        if not isinstance(clock, str) or _CLOCK.fullmatch(clock) is None:
            return False
        if self.start <= self.end:
            return self.start <= clock <= self.end
        return clock >= self.start or clock <= self.end

    def closing_at(self, now: datetime) -> datetime:
        """Return the configured closing minute for a time within this period."""
        hour, minute = divmod(_minute(self.end), 60)
        closing = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if self.start > self.end and now.strftime("%H:%M") >= self.start:
            closing += timedelta(days=1)
        return closing


def parse_task_periods(value) -> tuple[TaskPeriod, ...]:
    """Validate already decoded task period data while preserving user order."""
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError("自定义时段必须是列表")

    periods = []
    names = set()
    occupied_minutes = set()
    for index, entry in enumerate(value, 1):
        label = f"第 {index} 个自定义时段"
        if not isinstance(entry, dict):
            raise ValueError(f"{label}格式无效")
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{label}必须填写名称")
        name = name.strip()
        if name.casefold() in names:
            raise ValueError(f"{label}的名称重复")

        start, end, trigger = (entry.get(key) for key in ("start", "end", "trigger_time"))
        if any(not isinstance(clock, str) or _CLOCK.fullmatch(clock) is None for clock in (start, end, trigger)):
            raise ValueError(f"{label}的开始、结束和触发时间必须使用 HH:MM 格式")
        target = entry.get("target")
        if type(target) is not int or target < 0:
            raise ValueError(f"{label}的目标次数必须为非负整数")

        period = TaskPeriod(name, start, end, trigger, target)
        if not period.contains(trigger):
            raise ValueError(f"{label}的触发时间必须在时段内")
        first, last = _minute(start), _minute(end)
        if last < first:
            last += _MINUTES_PER_DAY
        minutes = {minute % _MINUTES_PER_DAY for minute in range(first, last + 1)}
        if not occupied_minutes.isdisjoint(minutes):
            raise ValueError(f"{label}与其他时段重叠")

        names.add(name.casefold())
        occupied_minutes.update(minutes)
        periods.append(period)
    return tuple(periods)


def _record_minute(record: dict) -> str | None:
    from core.yun import BEIJING_TIMEZONE, RUN_END_FIELDS, RUN_START_FIELDS

    for field in RUN_START_FIELDS + RUN_END_FIELDS:
        value = record.get(field)
        if not isinstance(value, str):
            continue
        value = value.strip()
        try:
            if _CLOCK_WITH_SECONDS.fullmatch(value):
                clock = time.fromisoformat(value)
            elif _TIMESTAMP.fullmatch(value):
                timestamp = datetime.fromisoformat(value)
                if timestamp.tzinfo is not None:
                    timestamp = timestamp.astimezone(BEIJING_TIMEZONE)
                clock = timestamp.time()
            else:
                continue
        except (ValueError, OverflowError):
            continue
        return clock.strftime("%H:%M")
    return None


def qualified_minute_counts(records) -> dict[str, int]:
    """Count confirmed cloud records by Beijing start minute, falling back to end time."""
    from core.yun import YunCore

    counts = {}
    seen_ids = set()
    for record in records or ():
        if not YunCore.is_run_record_qualified(record):
            continue
        record_id = YunCore.run_record_id(record)
        if record_id is not None and record_id in seen_ids:
            continue
        minute = _record_minute(record)
        if minute is None:
            continue
        counts[minute] = counts.get(minute, 0) + 1
        if record_id is not None:
            seen_ids.add(record_id)
    return counts


def effective_minute_counts(records, *, official_total: int | None = None) -> dict[str, int] | None:
    """按北京时间分配云端有效次数，缺少有效次数或必要钟点时返回待确认。"""
    from core.yun import YunCore

    entries = YunCore.effective_term_records(records, official_total=official_total)
    if entries is None:
        return None
    counts = {}
    for record, credited in entries:
        if credited == 0:
            continue
        minute = _record_minute(record)
        if minute is None:
            return None
        counts[minute] = counts.get(minute, 0) + credited
    return counts


def period_counts(periods: tuple[TaskPeriod, ...], minute_counts: dict[str, int] | None) -> list[int]:
    counts = minute_counts or {}
    return [sum(count for minute, count in counts.items() if period.contains(minute)) for period in periods]


def effective_period_counts(
    periods: tuple[TaskPeriod, ...],
    minute_counts: dict[str, int] | None,
    current_effective_runs: int | None,
) -> list[int | None]:
    window_counts = period_counts(periods, minute_counts) if minute_counts is not None else [None] * len(periods)
    return [
        current_effective_runs if period.covers_full_day else count
        for period, count in zip(periods, window_counts)
    ]
