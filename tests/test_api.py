from __future__ import annotations

import hashlib
import hmac
import json
from datetime import timedelta

from sla_breach_radar import db


def create_payload(**overrides):
    payload = {
        "event": "created",
        "external_id": "NW-9001",
        "title": "Fictional checkout timeout",
        "description": "Demo ticket for webhook ingestion tests.",
        "priority": "P1",
        "sla_mode": "24x7",
        "customer": "Northwind Analytics",
        "assignee": "Riley Chen",
        "occurred_at": "2026-12-22T12:00:00Z",
    }
    payload.update(overrides)
    return payload


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_dashboard_smoke(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "SLA Breach Radar" in response.text
    assert "Seed Sample Tickets" in response.text
    css = client.get("/static/styles.css")
    js = client.get("/static/app.js")
    assert css.status_code == 200
    assert js.status_code == 200
    assert "cdn" not in response.text.lower()


def test_webhook_creates_ticket_and_is_idempotent(client):
    first = client.post("/api/webhooks/tickets", json=create_payload())
    assert first.status_code == 200
    body = first.json()
    assert body["created"] is True
    ticket_id = body["ticket"]["id"]

    duplicate = client.post("/api/webhooks/tickets", json=create_payload())
    assert duplicate.status_code == 200
    assert duplicate.json()["created"] is False
    assert duplicate.json()["idempotent"] is True
    assert duplicate.json()["ticket"]["id"] == ticket_id

    listing = client.get("/api/tickets")
    assert listing.json()["count"] == 1


def test_webhook_state_transitions_and_priority_change(client, app, frozen_now):
    app.state.clock = lambda: frozen_now
    created = client.post(
        "/api/webhooks/tickets",
        json=create_payload(occurred_at="2026-12-22T14:50:00Z"),
    )
    ticket_id = created.json()["ticket"]["id"]

    responded = client.post(
        "/api/webhooks/tickets",
        json={
            "event": "responded",
            "external_id": "NW-9001",
            "occurred_at": "2026-12-22T14:55:00Z",
        },
    )
    assert responded.status_code == 200
    assert responded.json()["ticket"]["state"] == "responded"
    assert responded.json()["ticket"]["sla"]["first_response"]["met"] is True

    changed = client.post(
        "/api/webhooks/tickets",
        json={
            "event": "priority_changed",
            "external_id": "NW-9001",
            "priority": "P2",
            "occurred_at": "2026-12-22T14:56:00Z",
        },
    )
    assert changed.json()["ticket"]["priority"] == "P2"

    resolved = client.post(
        "/api/webhooks/tickets",
        json={
            "event": "resolved",
            "external_id": "NW-9001",
            "occurred_at": "2026-12-22T15:00:00Z",
        },
    )
    assert resolved.json()["ticket"]["state"] == "resolved"
    assert resolved.json()["ticket"]["sla"]["status"] == "met"

    detail = client.get(f"/api/tickets/{ticket_id}")
    events = [event["event_type"] for event in detail.json()["events"]]
    assert events == ["created", "responded", "priority_changed", "resolved"]
    assert detail.json()["sla"]["status"] == "met"


def test_api_respond_and_resolve(client, app, frozen_now):
    app.state.clock = lambda: frozen_now
    created = client.post(
        "/api/webhooks/tickets",
        json=create_payload(
            external_id="CR-9002",
            priority="P2",
            occurred_at=(frozen_now - timedelta(minutes=10)).isoformat().replace("+00:00", "Z"),
        ),
    )
    ticket_id = created.json()["ticket"]["id"]
    responded = client.post(f"/api/tickets/{ticket_id}/respond", json={})
    assert responded.status_code == 200
    assert responded.json()["ticket"]["state"] == "responded"

    resolved = client.post(f"/api/tickets/{ticket_id}/resolve", json={})
    assert resolved.status_code == 200
    assert resolved.json()["ticket"]["state"] == "resolved"
    assert resolved.json()["ticket"]["sla"]["status"] == "met"


def test_filters_search_and_urgency_sort(client, app, frozen_now):
    app.state.clock = lambda: frozen_now
    client.post("/api/demo/seed")
    listing = client.get("/api/tickets").json()["tickets"]
    statuses = [ticket["sla"]["status"] for ticket in listing]
    rank = ["breached", "at_risk", "on_track", "met"]
    assert statuses == sorted(statuses, key=rank.index)
    assert listing[0]["sla"]["status"] == "breached"

    p1 = client.get("/api/tickets", params={"priority": "P1"}).json()["tickets"]
    assert p1
    assert all(ticket["priority"] == "P1" for ticket in p1)

    breached = client.get("/api/tickets", params={"sla_status": "breached"}).json()["tickets"]
    assert breached
    assert all(ticket["sla"]["status"] == "breached" for ticket in breached)

    open_tickets = client.get("/api/tickets", params={"state": "open"}).json()["tickets"]
    assert all(ticket["state"] == "open" for ticket in open_tickets)

    search = client.get("/api/tickets", params={"q": "Northwind"}).json()["tickets"]
    assert search
    assert all("Northwind" in ticket["customer"] for ticket in search)


def test_summary_and_markdown_export(client, app, frozen_now):
    app.state.clock = lambda: frozen_now
    client.post("/api/demo/seed")
    summary = client.get("/api/summary").json()
    assert summary["total"] == 10
    assert summary["by_status"]["breached"] >= 1
    assert summary["by_status"]["at_risk"] >= 1
    assert summary["by_status"]["on_track"] >= 1
    assert summary["by_status"]["met"] >= 1
    assert summary["top_escalations"]
    assert "escalation_reason" in summary["top_escalations"][0]["sla"]

    export = client.get("/api/export/summary.md")
    assert export.status_code == 200
    assert "text/markdown" in export.headers["content-type"]
    text = export.text
    assert "# SLA Breach Radar" in text
    assert "Breached:" in text
    assert "Escalations" in text
    assert "NW-1001" in text
    assert "fictional" in text.lower()


def test_hmac_required_when_secret_set(client, monkeypatch):
    monkeypatch.setenv("SLA_WEBHOOK_SECRET", "demo-secret")
    payload = create_payload(external_id="NW-HMAC")
    raw = json.dumps(payload).encode("utf-8")

    missing = client.post(
        "/api/webhooks/tickets",
        content=raw,
        headers={"Content-Type": "application/json"},
    )
    assert missing.status_code == 401

    bad = client.post(
        "/api/webhooks/tickets",
        content=raw,
        headers={"Content-Type": "application/json", "X-SLA-Signature": "sha256=deadbeef"},
    )
    assert bad.status_code == 401

    digest = hmac.new(b"demo-secret", raw, hashlib.sha256).hexdigest()
    good = client.post(
        "/api/webhooks/tickets",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-SLA-Signature": f"sha256={digest}",
        },
    )
    assert good.status_code == 200
    assert good.json()["created"] is True


def test_webhook_without_secret_allows_unsigned_demo_mode(client, monkeypatch):
    monkeypatch.delenv("SLA_WEBHOOK_SECRET", raising=False)
    response = client.post("/api/webhooks/tickets", json=create_payload(external_id="NW-NOSEC"))
    assert response.status_code == 200


def test_sqlite_persistence_survives_new_app_instance(db_path, monkeypatch):
    monkeypatch.delenv("SLA_WEBHOOK_SECRET", raising=False)
    from fastapi.testclient import TestClient
    from sla_breach_radar.app import create_app

    with TestClient(create_app(db_path)) as first:
        created = first.post("/api/webhooks/tickets", json=create_payload(external_id="NW-PERSIST"))
        ticket_id = created.json()["ticket"]["id"]

    with TestClient(create_app(db_path)) as second:
        detail = second.get(f"/api/tickets/{ticket_id}")
        assert detail.status_code == 200
        assert detail.json()["ticket"]["external_id"] == "NW-PERSIST"

    with db.session(db_path) as conn:
        stored = db.get_ticket_by_external_id(conn, "NW-PERSIST")
        events = db.list_events(conn, stored["id"])
    assert stored is not None
    assert events[0]["event_type"] == "created"


def test_missing_ticket_returns_404(client):
    assert client.get("/api/tickets/999").status_code == 404
    assert client.post("/api/tickets/999/respond", json={}).status_code == 404


def test_invalid_filters_are_rejected(client):
    assert client.get("/api/tickets", params={"priority": "P9"}).status_code == 422
    assert client.get("/api/tickets", params={"sla_status": "late"}).status_code == 422
