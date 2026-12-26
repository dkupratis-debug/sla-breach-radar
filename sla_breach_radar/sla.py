"""Deterministic SLA policy engine.

Priority targets (first response / resolution):

- P1: 15 minutes / 4 hours
- P2: 1 hour / 8 hours
- P3: 4 hours / 24 hours
- P4: 24 hours / 72 hours

Clock modes:

- ``24x7``: wall-clock minutes in UTC
- ``business_hours``: Monday–Friday 09:00–17:00 UTC only

A ticket is ``at_risk`` when the active clock has 25% or less of its target
remaining and the deadline has not yet passed. Resolved tickets are ``met``
only when both first-response and resolution targets were satisfied.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any, Literal

Priority = Literal["P1", "P2", "P3", "P4"]
SlaMode = Literal["24x7", "business_hours"]
SlaStatus = Literal["on_track", "at_risk", "breached", "met"]
ClockKind = Literal["first_response", "resolution"]

PRIORITIES: tuple[Priority, ...] = ("P1", "P2", "P3", "P4")
SLA_MODES: tuple[SlaMode, ...] = ("24x7", "business_hours")
SLA_STATUSES: tuple[SlaStatus, ...] = ("breached", "at_risk", "on_track", "met")

BUSINESS_START = time(9, 0)
BUSINESS_END = time(17, 0)
AT_RISK_REMAINING_FRACTION = 0.25

STATUS_SORT_RANK = {"breached": 0, "at_risk": 1, "on_track": 2, "met": 3}
PRIORITY_SORT_RANK = {"P1": 0, "P2": 1, "P3": 2, "P4": 3}


@dataclass(frozen=True)
class SlaPolicy:
    priority: Priority
    first_response_minutes: int
    resolution_minutes: int

    @property
    def first_response_label(self) -> str:
        return format_duration(self.first_response_minutes)

    @property
    def resolution_label(self) -> str:
        return format_duration(self.resolution_minutes)


POLICIES: dict[Priority, SlaPolicy] = {
    "P1": SlaPolicy("P1", first_response_minutes=15, resolution_minutes=4 * 60),
    "P2": SlaPolicy("P2", first_response_minutes=60, resolution_minutes=8 * 60),
    "P3": SlaPolicy("P3", first_response_minutes=4 * 60, resolution_minutes=24 * 60),
    "P4": SlaPolicy("P4", first_response_minutes=24 * 60, resolution_minutes=72 * 60),
}


@dataclass(frozen=True)
class ClockBreakdown:
    kind: ClockKind
    target_minutes: int
    deadline: datetime
    completed_at: datetime | None
    elapsed_minutes: int
    remaining_minutes: int
    overdue_minutes: int
    status: SlaStatus
    met: bool | None


@dataclass(frozen=True)
class SlaSnapshot:
    status: SlaStatus
    remaining_minutes: int
    overdue_minutes: int
    next_deadline: datetime | None
    next_deadline_kind: ClockKind | None
    escalation_reason: str
    first_response: ClockBreakdown
    resolution: ClockBreakdown
    policy: SlaPolicy
    sla_mode: SlaMode
    evaluated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["next_deadline"] = isoformat_utc(self.next_deadline)
        payload["evaluated_at"] = isoformat_utc(self.evaluated_at)
        payload["first_response"]["deadline"] = isoformat_utc(self.first_response.deadline)
        payload["first_response"]["completed_at"] = isoformat_utc(self.first_response.completed_at)
        payload["resolution"]["deadline"] = isoformat_utc(self.resolution.deadline)
        payload["resolution"]["completed_at"] = isoformat_utc(self.resolution.completed_at)
        payload["policy"] = {
            "priority": self.policy.priority,
            "first_response_minutes": self.policy.first_response_minutes,
            "resolution_minutes": self.policy.resolution_minutes,
            "first_response_label": self.policy.first_response_label,
            "resolution_label": self.policy.resolution_label,
        }
        return payload


def ensure_utc(value: datetime) -> datetime:
    """Return a timezone-aware UTC datetime. Naive values are treated as UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def isoformat_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return ensure_utc(value).isoformat().replace("+00:00", "Z")


def parse_datetime(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return ensure_utc(value)
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return ensure_utc(datetime.fromisoformat(text))


def format_duration(minutes: int) -> str:
    minutes = abs(int(minutes))
    if minutes < 60:
        unit = "minute" if minutes == 1 else "minutes"
        return f"{minutes} {unit}"
    hours, rem = divmod(minutes, 60)
    if rem == 0:
        unit = "hour" if hours == 1 else "hours"
        return f"{hours} {unit}"
    hour_unit = "hour" if hours == 1 else "hours"
    min_unit = "minute" if rem == 1 else "minutes"
    return f"{hours} {hour_unit} {rem} {min_unit}"


def round_minutes(value: float) -> int:
    return int(round(value))


def is_weekend(value: datetime) -> bool:
    return ensure_utc(value).weekday() >= 5


def _at_open(value: datetime) -> datetime:
    value = ensure_utc(value)
    return value.replace(
        hour=BUSINESS_START.hour,
        minute=BUSINESS_START.minute,
        second=0,
        microsecond=0,
    )


def _at_close(value: datetime) -> datetime:
    value = ensure_utc(value)
    return value.replace(
        hour=BUSINESS_END.hour,
        minute=BUSINESS_END.minute,
        second=0,
        microsecond=0,
    )


def next_business_instant(value: datetime) -> datetime:
    """Snap ``value`` forward to the next instant inside business hours."""
    current = ensure_utc(value)
    while True:
        if is_weekend(current):
            days_ahead = 7 - current.weekday()
            current = _at_open(current + timedelta(days=days_ahead))
            continue
        open_at = _at_open(current)
        close_at = _at_close(current)
        if current < open_at:
            return open_at
        if current >= close_at:
            current = _at_open(current + timedelta(days=1))
            continue
        return current


def add_business_minutes(start: datetime, minutes: float) -> datetime:
    """Add business-hours minutes to ``start`` using UTC weekday windows."""
    if minutes < 0:
        raise ValueError("minutes must be non-negative")
    current = next_business_instant(start)
    remaining = float(minutes)
    if remaining == 0:
        return current
    while remaining > 0:
        close_at = _at_close(current)
        available = (close_at - current).total_seconds() / 60.0
        if remaining <= available + 1e-9:
            return current + timedelta(minutes=remaining)
        remaining -= available
        current = next_business_instant(close_at)
    return current


def business_minutes_between(start: datetime, end: datetime) -> float:
    """Count business-hours minutes in the half-open interval [start, end)."""
    start_utc = ensure_utc(start)
    end_utc = ensure_utc(end)
    if end_utc <= start_utc:
        return 0.0

    def time_microseconds(value: datetime | time) -> int:
        seconds = (value.hour * 60 + value.minute) * 60 + value.second
        return seconds * 1_000_000 + value.microsecond

    opening = time_microseconds(BUSINESS_START)
    daily = time_microseconds(BUSINESS_END) - opening

    def business_microseconds_before(value: datetime) -> int:
        # The proleptic Gregorian ordinal starts on Monday. Count complete
        # weeks and weekdays without stepping beyond the supported date range.
        weeks, days = divmod(value.toordinal() - 1, 7)
        total = (weeks * 5 + min(days, 5)) * daily
        if value.weekday() < 5:
            total += min(daily, max(0, time_microseconds(value) - opening))
        return total

    # Subtract integers before conversion so even extreme dates retain the
    # microseconds that matter at the deadline and risk boundaries.
    elapsed = business_microseconds_before(end_utc) - business_microseconds_before(start_utc)
    return elapsed / 60_000_000


def add_sla_minutes(start: datetime, minutes: float, sla_mode: SlaMode) -> datetime:
    start_utc = ensure_utc(start)
    if sla_mode == "24x7":
        return start_utc + timedelta(minutes=minutes)
    if sla_mode == "business_hours":
        return add_business_minutes(start_utc, minutes)
    raise ValueError(f"Unsupported SLA mode: {sla_mode}")


def elapsed_sla_minutes(start: datetime, end: datetime, sla_mode: SlaMode) -> float:
    start_utc = ensure_utc(start)
    end_utc = ensure_utc(end)
    if sla_mode == "24x7":
        return max(0.0, (end_utc - start_utc).total_seconds() / 60.0)
    if sla_mode == "business_hours":
        return business_minutes_between(start_utc, end_utc)
    raise ValueError(f"Unsupported SLA mode: {sla_mode}")


def get_policy(priority: str) -> SlaPolicy:
    if priority not in POLICIES:
        raise ValueError(f"Unsupported priority: {priority}")
    return POLICIES[priority]  # type: ignore[index]


def _clock_status(
    *,
    target_minutes: int,
    remaining_minutes: float,
    deadline_exceeded: bool,
    completed_at: datetime | None,
    met: bool | None,
) -> SlaStatus:
    if completed_at is not None:
        return "met" if met else "breached"
    if deadline_exceeded:
        return "breached"
    if remaining_minutes <= target_minutes * AT_RISK_REMAINING_FRACTION:
        return "at_risk"
    return "on_track"


def _build_clock(
    *,
    kind: ClockKind,
    created_at: datetime,
    completed_at: datetime | None,
    now: datetime,
    target_minutes: int,
    sla_mode: SlaMode,
) -> ClockBreakdown:
    deadline = add_sla_minutes(created_at, target_minutes, sla_mode)
    evaluation_end = completed_at if completed_at is not None else now
    elapsed = elapsed_sla_minutes(created_at, evaluation_end, sla_mode)
    remaining = target_minutes - elapsed
    remaining_rounded = round_minutes(remaining)
    overdue = max(0, -remaining_rounded)
    met: bool | None
    if completed_at is None:
        met = None
        # Deadline instant itself is still on time; breach starts after it.
        if evaluation_end > deadline:
            if remaining_rounded >= 0:
                remaining_rounded = -1
            overdue = max(overdue, -remaining_rounded)
        elif remaining_rounded < 0:
            remaining_rounded = 0
            overdue = 0
    else:
        met = completed_at <= deadline
        if met and remaining_rounded < 0:
            remaining_rounded = 0
            overdue = 0
        if not met and remaining_rounded >= 0:
            remaining_rounded = -1
            overdue = 1
    status = _clock_status(
        target_minutes=target_minutes,
        remaining_minutes=remaining,
        deadline_exceeded=evaluation_end > deadline,
        completed_at=completed_at,
        met=met,
    )
    return ClockBreakdown(
        kind=kind,
        target_minutes=target_minutes,
        deadline=deadline,
        completed_at=completed_at,
        elapsed_minutes=max(0, round_minutes(elapsed)),
        remaining_minutes=remaining_rounded,
        overdue_minutes=overdue,
        status=status,
        met=met,
    )


def _mode_label(sla_mode: SlaMode) -> str:
    if sla_mode == "business_hours":
        return "business hours (Mon–Fri 09:00–17:00 UTC)"
    return "24x7"


def _reason_for_open_clock(clock: ClockBreakdown, priority: str, sla_mode: SlaMode) -> str:
    target = format_duration(clock.target_minutes)
    kind = "first-response" if clock.kind == "first_response" else "resolution"
    mode = _mode_label(sla_mode)
    if clock.status == "breached":
        overdue = format_duration(max(clock.overdue_minutes, 1))
        return (
            f"{priority} {kind} SLA breached: {overdue} past the {target} target "
            f"under {mode}."
        )
    remaining = format_duration(max(clock.remaining_minutes, 0))
    if clock.status == "at_risk":
        return (
            f"{priority} {kind} SLA at risk: {remaining} remaining of the {target} "
            f"target under {mode}."
        )
    return (
        f"{priority} {kind} SLA on track: {remaining} remaining of the {target} "
        f"target under {mode}."
    )


def evaluate_ticket(
    *,
    priority: str,
    sla_mode: str,
    created_at: datetime,
    first_responded_at: datetime | None,
    resolved_at: datetime | None,
    now: datetime | None = None,
) -> SlaSnapshot:
    """Compute the current SLA snapshot for a ticket."""
    policy = get_policy(priority)
    if sla_mode not in SLA_MODES:
        raise ValueError(f"Unsupported SLA mode: {sla_mode}")
    mode: SlaMode = sla_mode  # type: ignore[assignment]
    created = ensure_utc(created_at)
    responded = ensure_utc(first_responded_at) if first_responded_at else None
    resolved = ensure_utc(resolved_at) if resolved_at else None
    evaluated_at = ensure_utc(now or datetime.now(UTC))

    # Resolving a ticket also satisfies first response if none was recorded.
    effective_response = responded or resolved

    first_response = _build_clock(
        kind="first_response",
        created_at=created,
        completed_at=effective_response,
        now=evaluated_at,
        target_minutes=policy.first_response_minutes,
        sla_mode=mode,
    )
    resolution = _build_clock(
        kind="resolution",
        created_at=created,
        completed_at=resolved,
        now=evaluated_at,
        target_minutes=policy.resolution_minutes,
        sla_mode=mode,
    )

    if resolved is not None:
        if first_response.met and resolution.met:
            status: SlaStatus = "met"
            remaining = min(first_response.remaining_minutes, resolution.remaining_minutes)
            overdue = 0
            next_deadline = None
            next_kind = None
            reason = (
                f"{policy.priority} SLA met: first response in "
                f"{format_duration(first_response.elapsed_minutes)} and resolution in "
                f"{format_duration(resolution.elapsed_minutes)}, within "
                f"{policy.first_response_label} / {policy.resolution_label} targets "
                f"under {_mode_label(mode)}."
            )
        else:
            status = "breached"
            missed: list[str] = []
            if not first_response.met:
                missed.append(
                    "first response "
                    f"({format_duration(first_response.elapsed_minutes)} vs "
                    f"{policy.first_response_label} target)"
                )
            if not resolution.met:
                missed.append(
                    "resolution "
                    f"({format_duration(resolution.elapsed_minutes)} vs "
                    f"{policy.resolution_label} target)"
                )
            remaining = min(first_response.remaining_minutes, resolution.remaining_minutes)
            overdue = max(first_response.overdue_minutes, resolution.overdue_minutes)
            next_deadline = None
            next_kind = None
            reason = (
                f"{policy.priority} SLA breached after resolution: missed "
                + " and ".join(missed)
                + f" under {_mode_label(mode)}."
            )
        return SlaSnapshot(
            status=status,
            remaining_minutes=remaining,
            overdue_minutes=overdue,
            next_deadline=next_deadline,
            next_deadline_kind=next_kind,
            escalation_reason=reason,
            first_response=first_response,
            resolution=resolution,
            policy=policy,
            sla_mode=mode,
            evaluated_at=evaluated_at,
        )

    active = first_response if effective_response is None else resolution
    if first_response.status == "breached" or resolution.status == "breached":
        status = "breached"
        breached_clock = first_response if first_response.status == "breached" else resolution
        reason = _reason_for_open_clock(breached_clock, policy.priority, mode)
        remaining = breached_clock.remaining_minutes
        overdue = breached_clock.overdue_minutes
        next_deadline = breached_clock.deadline
        next_kind = breached_clock.kind
    elif active.status == "at_risk" or (
        effective_response is None and resolution.status == "at_risk"
    ):
        status = "at_risk"
        risk_clock = active if active.status == "at_risk" else resolution
        reason = _reason_for_open_clock(risk_clock, policy.priority, mode)
        remaining = risk_clock.remaining_minutes
        overdue = 0
        next_deadline = risk_clock.deadline
        next_kind = risk_clock.kind
    else:
        status = "on_track"
        reason = _reason_for_open_clock(active, policy.priority, mode)
        remaining = active.remaining_minutes
        overdue = 0
        next_deadline = active.deadline
        next_kind = active.kind

    return SlaSnapshot(
        status=status,
        remaining_minutes=remaining,
        overdue_minutes=overdue,
        next_deadline=next_deadline,
        next_deadline_kind=next_kind,
        escalation_reason=reason,
        first_response=first_response,
        resolution=resolution,
        policy=policy,
        sla_mode=mode,
        evaluated_at=evaluated_at,
    )


def ticket_sort_key(snapshot: SlaSnapshot, priority: str, created_at: datetime) -> tuple:
    """Sort by urgency: breached, at risk, on track, then met; soonest deadline first."""
    return (
        STATUS_SORT_RANK[snapshot.status],
        snapshot.next_deadline or datetime.max.replace(tzinfo=UTC),
        PRIORITY_SORT_RANK.get(priority, 99),
        ensure_utc(created_at),
    )
