"""Timestamp failures must not poison the queue or misstate SLA urgency."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sla_breach_radar import db
from sla_breach_radar.sla import evaluate_ticket


def create(client, *, occurred_at="2026-12-22T12:00:00Z", **fields):
    return client.post(
        "/api/webhooks/tickets",
        json={
            "event": "created",
            "external_id": "FICTIONAL-BOUNDARY",
            "title": "Fictional clock check",
            "priority": "P1",
            "occurred_at": occurred_at,
            **fields,
        },
    )


def saved_state(db_path):
    with db.session(db_path) as conn:
        tickets = db.list_tickets(conn)
        events = [db.list_events(conn, ticket["id"]) for ticket in tickets]
    return tickets, events


@pytest.mark.parametrize("sla_mode", ["24x7", "business_hours"])
def test_unrepresentable_deadline_rolls_back_ticket_and_event(app, db_path, sla_mode):
    with TestClient(app, raise_server_exceptions=False) as client:
        response = create(client, occurred_at="9999-12-31T23:50:00Z", sla_mode=sla_mode)
        assert response.status_code == 422
        assert saved_state(db_path) == ([], [])
        for route in ["/api/tickets", "/api/summary", "/api/export/summary.md"]:
            assert client.get(route).status_code == 200
        assert create(client).status_code == 200


def test_priority_change_cannot_commit_an_unrepresentable_deadline(app, db_path):
    with TestClient(app, raise_server_exceptions=False) as client:
        assert create(client, occurred_at="9999-12-29T12:00:00Z").status_code == 200
        before = saved_state(db_path)
        response = client.post(
            "/api/webhooks/tickets",
            json={
                "event": "priority_changed",
                "external_id": "FICTIONAL-BOUNDARY",
                "priority": "P4",
                "occurred_at": "9999-12-29T13:00:00Z",
            },
        )
        assert response.status_code == 422
        assert saved_state(db_path) == before
        assert client.get("/api/tickets/1").status_code == 200


@pytest.mark.parametrize("timestamp", ["0001-01-01T00:00:00+01:00", "9999-12-31T23:59:00-01:00"])
@pytest.mark.parametrize("route", ["webhook", "respond", "resolve"])
def test_utc_conversion_overflow_is_a_validation_error(app, db_path, timestamp, route):
    with TestClient(app, raise_server_exceptions=False) as client:
        assert create(client).status_code == 200
        before = saved_state(db_path)
        if route == "webhook":
            response = create(client, external_id="FICTIONAL-OVERFLOW", occurred_at=timestamp)
        else:
            response = client.post(f"/api/tickets/1/{route}", json={"occurred_at": timestamp})
        assert response.status_code == 422
        assert saved_state(db_path) == before


@pytest.mark.parametrize("source", ["api", "webhook"])
@pytest.mark.parametrize("event", ["responded", "resolved"])
def test_new_response_or_resolution_cannot_predate_creation(client, db_path, source, event):
    assert create(client).status_code == 200
    before = saved_state(db_path)
    payload = {"occurred_at": "2026-12-22T11:59:00Z"}
    if source == "api":
        action = "respond" if event == "responded" else "resolve"
        response = client.post(f"/api/tickets/1/{action}", json=payload)
    else:
        response = client.post(
            "/api/webhooks/tickets",
            json={
                **payload,
                "event": event,
                "external_id": "FICTIONAL-BOUNDARY",
            },
        )
    assert response.status_code == 422
    assert saved_state(db_path) == before


@pytest.mark.parametrize("source", ["api", "webhook"])
def test_new_resolution_cannot_predate_first_response(client, db_path, source):
    assert create(client).status_code == 200
    assert (
        client.post(
            "/api/tickets/1/respond",
            json={
                "occurred_at": "2026-12-22T12:10:00Z",
            },
        ).status_code
        == 200
    )
    before = saved_state(db_path)
    payload = {"occurred_at": "2026-12-22T12:05:00Z"}
    if source == "api":
        response = client.post("/api/tickets/1/resolve", json=payload)
    else:
        response = client.post(
            "/api/webhooks/tickets",
            json={
                **payload,
                "event": "resolved",
                "external_id": "FICTIONAL-BOUNDARY",
            },
        )
    assert response.status_code == 422
    assert saved_state(db_path) == before


def test_equal_instants_and_repeated_actions_preserve_idempotency(client, db_path):
    assert create(client).status_code == 200
    same = {"occurred_at": "2026-12-22T13:00:00+01:00"}
    assert client.post("/api/tickets/1/respond", json=same).status_code == 200
    before = saved_state(db_path)
    assert (
        client.post(
            "/api/tickets/1/respond",
            json={
                "occurred_at": "2026-12-22T11:59:00Z",
            },
        ).status_code
        == 200
    )
    assert saved_state(db_path) == before
    assert client.post("/api/tickets/1/resolve", json=same).status_code == 200
    before = saved_state(db_path)
    assert (
        client.post(
            "/api/tickets/1/resolve",
            json={
                "occurred_at": "2026-12-22T11:59:00Z",
            },
        ).status_code
        == 200
    )
    assert saved_state(db_path) == before


@pytest.mark.parametrize(
    ("priority", "elapsed_seconds", "expected"),
    [
        ("P1", 675, "at_risk"),
        ("P1", 674, "on_track"),
        ("P2", 2676, "on_track"),
        ("P2", 2700, "at_risk"),
    ],
)
def test_risk_threshold_uses_unrounded_remaining_time(priority, elapsed_seconds, expected):
    created = datetime(2026, 12, 22, 12, tzinfo=UTC)
    snapshot = evaluate_ticket(
        priority=priority,
        sla_mode="24x7",
        created_at=created,
        first_responded_at=None,
        resolved_at=None,
        now=created + timedelta(seconds=elapsed_seconds),
    )
    assert snapshot.first_response.status == expected


def test_mixed_calendar_queue_and_export_sort_by_actual_deadline(app, client):
    app.state.clock = lambda: datetime(2026, 12, 18, 16, 55, tzinfo=UTC)
    assert (
        create(
            client,
            occurred_at="2026-12-18T16:55:00Z",
            external_id="FICTIONAL-BUSINESS",
            sla_mode="business_hours",
        ).status_code
        == 200
    )
    assert (
        create(
            client,
            occurred_at="2026-12-18T16:25:00Z",
            external_id="FICTIONAL-CONTINUOUS",
            priority="P2",
        ).status_code
        == 200
    )
    tickets = client.get("/api/tickets").json()["tickets"]
    assert [ticket["external_id"] for ticket in tickets] == [
        "FICTIONAL-CONTINUOUS",
        "FICTIONAL-BUSINESS",
    ]
    markdown = client.get("/api/export/summary.md").text
    assert markdown.index("FICTIONAL-CONTINUOUS") < markdown.index("FICTIONAL-BUSINESS")
