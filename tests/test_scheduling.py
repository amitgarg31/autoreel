from __future__ import annotations

from datetime import UTC, datetime, time

from autoreel.scheduling import next_free_slot
from autoreel.settings import ScheduleConfig

MON_WED_FRI = ScheduleConfig(publish_days=["mon", "wed", "fri"], publish_time=time(13, 30))
SATURDAY = datetime(2026, 10, 24, 6, 0, tzinfo=UTC)


def test_first_slot_is_the_next_publish_day() -> None:
    assert next_free_slot(MON_WED_FRI, [], SATURDAY) == datetime(2026, 10, 26, 13, 30, tzinfo=UTC)


def test_taken_days_are_skipped() -> None:
    taken = [datetime(2026, 10, 26, 13, 30, tzinfo=UTC), datetime(2026, 10, 28, 9, 0, tzinfo=UTC)]
    assert next_free_slot(MON_WED_FRI, taken, SATURDAY) == datetime(
        2026, 10, 30, 13, 30, tzinfo=UTC
    )


def test_todays_slot_counts_only_if_it_is_still_ahead() -> None:
    monday_morning = datetime(2026, 10, 26, 9, 0, tzinfo=UTC)
    monday_evening = datetime(2026, 10, 26, 18, 0, tzinfo=UTC)
    assert next_free_slot(MON_WED_FRI, [], monday_morning).day == 26
    assert next_free_slot(MON_WED_FRI, [], monday_evening).day == 28


def test_publish_time_is_in_the_schedule_timezone() -> None:
    kolkata = ScheduleConfig(
        timezone="Asia/Kolkata", publish_days=["mon"], publish_time=time(19, 0)
    )
    # 19:00 IST is 13:30 UTC.
    assert next_free_slot(kolkata, [], SATURDAY) == datetime(2026, 10, 26, 13, 30, tzinfo=UTC)


def test_free_slots_lists_only_empty_days_inside_the_window() -> None:
    from autoreel.scheduling import free_slots

    daily = ScheduleConfig(
        publish_days=["mon", "tue", "wed", "thu", "fri", "sat", "sun"], publish_time=time(13, 30)
    )
    friday_evening = datetime(2026, 10, 30, 18, 0, tzinfo=UTC)
    taken = [datetime(2026, 11, 2, 13, 30, tzinfo=UTC)]  # Monday already has a reel
    slots = free_slots(daily, taken, friday_evening, days=7)
    assert [s.day for s in slots] == [31, 1, 3, 4, 5, 6]
