"""Independent day-window reference for the fixed UTC business calendar."""

import random
from datetime import UTC, datetime, time, timedelta, timezone

import pytest
from sla_breach_radar.sla import business_minutes_between


def reference_minutes(start, end):
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    if end <= start:
        return 0.0
    day = start.date()
    total = timedelta()
    while day <= end.date():
        if day.weekday() < 5:
            opening = datetime.combine(day, time(9), UTC)
            closing = datetime.combine(day, time(17), UTC)
            overlap = min(end, closing) - max(start, opening)
            if overlap > timedelta():
                total += overlap
        if day == end.date():
            break
        day += timedelta(days=1)
    return total.total_seconds() / 60


@pytest.mark.parametrize(
    ("start_hour", "start_minute", "end_hour", "expected"),
    [
        (9, 0, 18, 480),
        (17, 0, 18, 0),
        (16, 30, 23, 30),
        (18, 0, 19, 0),
    ],
)
def test_maximum_date_interval_does_not_require_a_next_day(
    start_hour,
    start_minute,
    end_hour,
    expected,
):
    start = datetime(9999, 12, 31, start_hour, start_minute, tzinfo=UTC)
    end = datetime(9999, 12, 31, end_hour, tzinfo=UTC)
    assert business_minutes_between(start, end) == expected


def test_business_calendar_matches_independent_day_windows():
    rng = random.Random(20261226)
    for _ in range(200):
        start = datetime(2024, 1, 1, tzinfo=UTC) + timedelta(
            days=rng.randrange(1100),
            seconds=rng.randrange(86400),
            microseconds=rng.randrange(1000000),
        )
        end = start + timedelta(
            days=rng.randrange(24),
            seconds=rng.randrange(86400),
            microseconds=rng.randrange(1000000),
        )
        assert business_minutes_between(start, end) == pytest.approx(
            reference_minutes(start, end),
            abs=1e-10,
            rel=0,
        )
        assert business_minutes_between(end, start) == 0


@pytest.mark.parametrize("year", [1, 2026, 9999])
def test_one_microsecond_is_preserved_even_at_extreme_years(year):
    # January 4 is chosen only as a starting point; advance safely to a weekday.
    start = datetime(year, 1, 4, 10, tzinfo=UTC)
    while start.weekday() >= 5:
        start += timedelta(days=1)
    assert business_minutes_between(start, start + timedelta(microseconds=1)) == 1 / 60000000


def test_offsets_and_weekend_crossing_use_utc_windows():
    start = datetime(2026, 12, 18, 9, 30, tzinfo=timezone(timedelta(hours=-7)))
    end = datetime(2026, 12, 21, 10, 15, tzinfo=timezone(timedelta(hours=1)))
    assert business_minutes_between(start, end) == 45
