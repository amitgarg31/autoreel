"""Assign each new reel the next free publish slot from settings.yaml's schedule."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from autoreel.settings import ScheduleConfig

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
# A year of days is far more than any real schedule needs; it only stops a runaway loop.
_SEARCH_DAYS = 366


def next_free_slot(schedule: ScheduleConfig, taken: Iterable[datetime], now: datetime) -> datetime:
    """The first publish slot strictly after `now` on a day that has no reel yet, in UTC."""
    zone = ZoneInfo(schedule.timezone)
    taken_days: set[date] = {slot.astimezone(zone).date() for slot in taken}
    local_now = now.astimezone(zone)
    publish_days = {WEEKDAYS.index(day) for day in schedule.publish_days}

    for offset in range(_SEARCH_DAYS):
        day = local_now.date() + timedelta(days=offset)
        if day.weekday() not in publish_days or day in taken_days:
            continue
        slot = datetime.combine(day, schedule.publish_time, tzinfo=zone)
        if slot > local_now:
            return slot.astimezone(UTC)
    raise ValueError("no free publish slot in the next year; check schedule.publish_days")


def free_slots(
    schedule: ScheduleConfig, taken: Iterable[datetime], now: datetime, days: int
) -> list[datetime]:
    """Every publish slot after `now` and within `days` that has no reel yet, in UTC."""
    existing = list(taken)
    horizon = now + timedelta(days=days)
    slots: list[datetime] = []
    while True:
        slot = next_free_slot(schedule, [*existing, *slots], now)
        if slot > horizon:
            return slots
        slots.append(slot)
