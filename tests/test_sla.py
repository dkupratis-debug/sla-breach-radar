from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sla_breach_radar.sla import (
    add_sla_minutes,
    business_minutes_between,
    elapsed_sla_minutes,
    evaluate_ticket,
    next_business_instant,
)


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


def test_policy_targets_are_documented():
    snapshot = evaluate_ticket(
        priority="P1",
        sla_mode="24x7",
        created_at=utc(2026, 12, 22, 12, 0),
        first_responded_at=None,
        resolved_at=None,
        now=utc(2026, 12, 22, 12, 0),
    )
    assert snapshot.policy.first_response_minutes == 15
    assert snapshot.policy.resolution_minutes == 240
    p4 = evaluate_ticket(
        priority="P4",
        sla_mode="24x7",
        created_at=utc(2026, 12, 22, 12, 0),
        first_responded_at=None,
        resolved_at=None,
        now=utc(2026, 12, 22, 12, 0),
    )
    assert p4.policy.first_response_minutes == 24 * 60
    assert p4.policy.resolution_minutes == 72 * 60


def test_24x7_on_track_at_risk_and_breach():
    created = utc(2026, 12, 22, 12, 0)
    on_track = evaluate_ticket(
        priority="P1",
        sla_mode="24x7",
        created_at=created,
        first_responded_at=None,
        resolved_at=None,
        now=created + timedelta(minutes=5),
    )
    assert on_track.status == "on_track"
    assert on_track.remaining_minutes == 10
    assert on_track.next_deadline == created + timedelta(minutes=15)
    assert "on track" in on_track.escalation_reason

    at_risk = evaluate_ticket(
        priority="P1",
        sla_mode="24x7",
        created_at=created,
        first_responded_at=None,
        resolved_at=None,
        now=created + timedelta(minutes=12),
    )
    assert at_risk.status == "at_risk"
    assert at_risk.remaining_minutes == 3
    assert "at risk" in at_risk.escalation_reason

    breached = evaluate_ticket(
        priority="P1",
        sla_mode="24x7",
        created_at=created,
        first_responded_at=None,
        resolved_at=None,
        now=created + timedelta(minutes=20),
    )
    assert breached.status == "breached"
    assert breached.remaining_minutes < 0
    assert breached.overdue_minutes == 5
    assert "breached" in breached.escalation_reason


def test_deadline_instant_is_still_on_time():
    created = utc(2026, 12, 22, 12, 0)
    snapshot = evaluate_ticket(
        priority="P1",
        sla_mode="24x7",
        created_at=created,
        first_responded_at=created + timedelta(minutes=15),
        resolved_at=None,
        now=created + timedelta(minutes=15),
    )
    assert snapshot.first_response.met is True
    assert snapshot.status == "on_track"


def test_resolved_met_and_resolved_breached():
    created = utc(2026, 12, 22, 8, 0)
    met = evaluate_ticket(
        priority="P2",
        sla_mode="24x7",
        created_at=created,
        first_responded_at=created + timedelta(minutes=20),
        resolved_at=created + timedelta(hours=3),
        now=created + timedelta(hours=4),
    )
    assert met.status == "met"
    assert met.next_deadline is None
    assert "SLA met" in met.escalation_reason

    missed = evaluate_ticket(
        priority="P2",
        sla_mode="24x7",
        created_at=created,
        first_responded_at=created + timedelta(hours=2),
        resolved_at=created + timedelta(hours=3),
        now=created + timedelta(hours=4),
    )
    assert missed.status == "breached"
    assert "first response" in missed.escalation_reason


def test_resolve_without_explicit_response_counts_as_response():
    created = utc(2026, 12, 22, 8, 0)
    snapshot = evaluate_ticket(
        priority="P3",
        sla_mode="24x7",
        created_at=created,
        first_responded_at=None,
        resolved_at=created + timedelta(hours=2),
        now=created + timedelta(hours=3),
    )
    assert snapshot.status == "met"
    assert snapshot.first_response.completed_at == created + timedelta(hours=2)


def test_business_hours_weekend_and_after_hours_snap_forward():
    saturday = utc(2026, 12, 19, 12, 0)
    assert next_business_instant(saturday) == utc(2026, 12, 21, 9, 0)

    monday_early = utc(2026, 12, 21, 8, 15)
    assert next_business_instant(monday_early) == utc(2026, 12, 21, 9, 0)

    monday_late = utc(2026, 12, 21, 17, 0)
    assert next_business_instant(monday_late) == utc(2026, 12, 22, 9, 0)


def test_business_hours_deadline_crosses_friday_evening_into_monday():
    friday_late = utc(2026, 12, 18, 16, 50)
    deadline = add_sla_minutes(friday_late, 15, "business_hours")
    assert deadline == utc(2026, 12, 21, 9, 5)


def test_business_hours_weekend_ticket_starts_monday_morning():
    saturday = utc(2026, 12, 19, 11, 0)
    deadline = add_sla_minutes(saturday, 60, "business_hours")
    assert deadline == utc(2026, 12, 21, 10, 0)
    elapsed = elapsed_sla_minutes(saturday, utc(2026, 12, 20, 18, 0), "business_hours")
    assert elapsed == 0


def test_business_hours_full_day_and_overnight_elapsed():
    monday_open = utc(2026, 12, 21, 9, 0)
    assert add_sla_minutes(monday_open, 480, "business_hours") == utc(2026, 12, 21, 17, 0)
    assert add_sla_minutes(monday_open, 481, "business_hours") == utc(2026, 12, 22, 9, 1)
    elapsed = business_minutes_between(utc(2026, 12, 18, 16, 0), utc(2026, 12, 21, 10, 0))
    assert elapsed == 120


def test_business_hours_p1_breach_uses_business_minutes():
    created = utc(2026, 12, 18, 16, 50)  # Friday
    still_open_monday = evaluate_ticket(
        priority="P1",
        sla_mode="business_hours",
        created_at=created,
        first_responded_at=None,
        resolved_at=None,
        now=utc(2026, 12, 21, 9, 4),
    )
    assert still_open_monday.status == "at_risk"
    assert still_open_monday.next_deadline == utc(2026, 12, 21, 9, 5)

    breached = evaluate_ticket(
        priority="P1",
        sla_mode="business_hours",
        created_at=created,
        first_responded_at=None,
        resolved_at=None,
        now=utc(2026, 12, 21, 9, 6),
    )
    assert breached.status == "breached"
    assert "business hours" in breached.escalation_reason


def test_naive_datetimes_are_treated_as_utc():
    created = datetime(2026, 12, 22, 12, 0)
    snapshot = evaluate_ticket(
        priority="P2",
        sla_mode="24x7",
        created_at=created,
        first_responded_at=None,
        resolved_at=None,
        now=datetime(2026, 12, 22, 12, 30),
    )
    assert snapshot.status == "on_track"
    assert snapshot.next_deadline == utc(2026, 12, 22, 13, 0)


@pytest.mark.parametrize(
    ("priority", "first_response", "resolution"),
    [
        ("P1", 15, 240),
        ("P2", 60, 480),
        ("P3", 240, 1440),
        ("P4", 1440, 4320),
    ],
)
def test_all_priority_deadlines_24x7(priority, first_response, resolution):
    created = utc(2026, 12, 22, 10, 0)
    snapshot = evaluate_ticket(
        priority=priority,
        sla_mode="24x7",
        created_at=created,
        first_responded_at=None,
        resolved_at=None,
        now=created,
    )
    assert snapshot.first_response.deadline == created + timedelta(minutes=first_response)
    assert snapshot.resolution.deadline == created + timedelta(minutes=resolution)
