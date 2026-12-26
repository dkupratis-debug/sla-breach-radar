"""FastAPI application: REST API, webhook ingestion, and dashboard."""

from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from sla_breach_radar import db
from sla_breach_radar.export import render_summary_markdown
from sla_breach_radar.seed import sample_tickets
from sla_breach_radar.sla import (
    PRIORITIES,
    SLA_MODES,
    SLA_STATUSES,
    SlaSnapshot,
    ensure_utc,
    evaluate_ticket,
    isoformat_utc,
    ticket_sort_key,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
TICKET_STATES = ("open", "responded", "resolved")
WebhookEvent = Literal["created", "responded", "resolved", "priority_changed"]
DEMO_SEED_TRUTHY = {"1", "true", "yes"}
DEMO_SEED_DISABLED_DETAIL = (
    "Demo seeding is disabled unless SLA_ENABLE_DEMO_SEED=true is set."
)


def demo_seed_enabled() -> bool:
    value = os.environ.get("SLA_ENABLE_DEMO_SEED", "").strip().lower()
    return value in DEMO_SEED_TRUTHY


class EventTimePayload(BaseModel):
    occurred_at: datetime | None = None

    @field_validator("occurred_at")
    @classmethod
    def validate_event_time(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        try:
            return ensure_utc(value)
        except OverflowError as exc:
            raise ValueError("occurred_at must be representable in UTC") from exc


class WebhookPayload(EventTimePayload):
    event: WebhookEvent
    external_id: str = Field(min_length=1, max_length=120)
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=4000)
    priority: str | None = None
    sla_mode: str | None = None
    customer: str | None = Field(default=None, max_length=200)
    assignee: str | None = Field(default=None, max_length=200)

    @field_validator("external_id")
    @classmethod
    def strip_external_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("external_id is required")
        return cleaned

    @field_validator("priority")
    @classmethod
    def validate_priority(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if value not in PRIORITIES:
            raise ValueError("priority must be one of P1, P2, P3, P4")
        return value

    @field_validator("sla_mode")
    @classmethod
    def validate_mode(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if value not in SLA_MODES:
            raise ValueError("sla_mode must be 24x7 or business_hours")
        return value


class ActionPayload(EventTimePayload):
    note: str | None = Field(default=None, max_length=1000)


def utcnow() -> datetime:
    return datetime.now(UTC)


def serialize_ticket(ticket: dict[str, Any], snapshot: SlaSnapshot) -> dict[str, Any]:
    return {
        "id": ticket["id"],
        "external_id": ticket["external_id"],
        "title": ticket["title"],
        "description": ticket["description"],
        "priority": ticket["priority"],
        "state": ticket["state"],
        "sla_mode": ticket["sla_mode"],
        "customer": ticket["customer"],
        "assignee": ticket["assignee"],
        "created_at": isoformat_utc(ticket["created_at"]),
        "first_responded_at": isoformat_utc(ticket["first_responded_at"]),
        "resolved_at": isoformat_utc(ticket["resolved_at"]),
        "updated_at": isoformat_utc(ticket["updated_at"]),
        "sla": snapshot.to_dict(),
    }


def serialize_event(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": event["id"],
        "ticket_id": event["ticket_id"],
        "event_type": event["event_type"],
        "source": event["source"],
        "payload": event["payload"],
        "created_at": isoformat_utc(event["created_at"]),
    }


def snapshot_for(ticket: dict[str, Any], now: datetime) -> SlaSnapshot:
    return evaluate_ticket(
        priority=ticket["priority"],
        sla_mode=ticket["sla_mode"],
        created_at=ticket["created_at"],
        first_responded_at=ticket["first_responded_at"],
        resolved_at=ticket["resolved_at"],
        now=now,
    )


def snapshot_before_commit(ticket: dict[str, Any], now: datetime) -> SlaSnapshot:
    """Reject an unrepresentable deadline while the mutation can still roll back."""
    try:
        return snapshot_for(ticket, now)
    except OverflowError as exc:
        raise HTTPException(
            status_code=422, detail="Ticket timestamps and priority exceed the supported date range"
        ) from exc


def verify_webhook_signature(secret: str, body: bytes, header_value: str | None) -> bool:
    if not header_value:
        return False
    provided = header_value.strip()
    if provided.lower().startswith("sha256="):
        provided = provided.split("=", 1)[1].strip()
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if len(provided) != len(expected):
        return False
    return hmac.compare_digest(provided, expected)


def _matches_query(ticket: dict[str, Any], query: str) -> bool:
    haystack = " ".join(
        [
            ticket["external_id"],
            ticket["title"],
            ticket["description"],
            ticket["customer"],
            ticket["assignee"],
            ticket["priority"],
        ]
    ).lower()
    return query.lower() in haystack


def build_summary(serialized: list[dict[str, Any]]) -> dict[str, Any]:
    by_status = {status: 0 for status in SLA_STATUSES}
    by_priority: dict[str, dict[str, int]] = {
        priority: {"total": 0, **{status: 0 for status in SLA_STATUSES}}
        for priority in PRIORITIES
    }
    for ticket in serialized:
        status = ticket["sla"]["status"]
        priority = ticket["priority"]
        by_status[status] += 1
        by_priority[priority]["total"] += 1
        by_priority[priority][status] += 1
    top = [
        ticket
        for ticket in serialized
        if ticket["sla"]["status"] in {"breached", "at_risk"}
    ][:5]
    return {
        "total": len(serialized),
        "by_status": by_status,
        "by_priority": by_priority,
        "top_escalations": top,
    }


def create_app(db_path: str | None = None) -> FastAPI:
    resolved_db_path = db.get_db_path(db_path)
    app = FastAPI(
        title="SLA Breach Radar",
        description="Ticket SLA tracker and escalation monitor",
        version="0.1.0",
    )
    app.state.db_path = resolved_db_path
    app.state.clock = utcnow

    db.init_db(resolved_db_path)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    def now() -> datetime:
        clock = getattr(app.state, "clock", utcnow)
        return ensure_utc(clock())

    def load_serialized_tickets() -> list[dict[str, Any]]:
        current = now()
        with db.session(resolved_db_path) as conn:
            tickets = db.list_tickets(conn)
        ranked = []
        for ticket in tickets:
            snapshot = snapshot_for(ticket, current)
            ranked.append(
                (
                    ticket_sort_key(snapshot, ticket["priority"], ticket["created_at"]),
                    ticket,
                    snapshot,
                )
            )
        ranked.sort(key=lambda item: item[0])
        return [serialize_ticket(ticket, snapshot) for _, ticket, snapshot in ranked]

    def get_ticket_or_404(ticket_id: int) -> dict[str, Any]:
        with db.session(resolved_db_path) as conn:
            ticket = db.get_ticket(conn, ticket_id)
        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found")
        return ticket

    def apply_created(
        conn, payload: WebhookPayload, occurred_at: datetime
    ) -> tuple[dict[str, Any], bool]:
        existing = db.get_ticket_by_external_id(conn, payload.external_id)
        if existing is not None:
            return existing, False
        if not payload.title or not payload.priority:
            raise HTTPException(
                status_code=422,
                detail="created events require title and priority",
            )
        try:
            ticket = db.insert_ticket(
                conn,
                external_id=payload.external_id,
                title=payload.title.strip(),
                description=(payload.description or "").strip(),
                priority=payload.priority,
                sla_mode=payload.sla_mode or "24x7",
                customer=(payload.customer or "").strip(),
                assignee=(payload.assignee or "").strip(),
                created_at=occurred_at,
            )
        except sqlite3.IntegrityError:
            existing = db.get_ticket_by_external_id(conn, payload.external_id)
            if existing is not None:
                return existing, False
            raise
        db.add_event(
            conn,
            ticket_id=ticket["id"],
            event_type="created",
            source="webhook",
            payload=payload.model_dump(mode="json"),
            created_at=occurred_at,
        )
        return ticket, True

    def apply_responded(
        conn,
        ticket: dict[str, Any],
        occurred_at: datetime,
        source: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        current = db.get_ticket(conn, ticket["id"]) or ticket
        if current["state"] == "resolved" or current["resolved_at"] is not None:
            raise HTTPException(status_code=409, detail="Resolved tickets cannot be responded to")
        if current["first_responded_at"] is not None:
            return current
        if occurred_at < current["created_at"]:
            raise HTTPException(status_code=422, detail="Response cannot precede ticket creation")
        updated = db.update_ticket(
            conn,
            current["id"],
            first_responded_at=occurred_at,
            state="responded",
            updated_at=occurred_at,
        )
        db.add_event(
            conn,
            ticket_id=current["id"],
            event_type="responded",
            source=source,
            payload=payload,
            created_at=occurred_at,
        )
        return updated

    def apply_resolved(
        conn,
        ticket: dict[str, Any],
        occurred_at: datetime,
        source: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        current = db.get_ticket(conn, ticket["id"]) or ticket
        if current["state"] == "resolved" or current["resolved_at"] is not None:
            return current
        if occurred_at < current["created_at"]:
            raise HTTPException(status_code=422, detail="Resolution cannot precede ticket creation")
        if (
            current["first_responded_at"] is not None
            and occurred_at < current["first_responded_at"]
        ):
            raise HTTPException(status_code=422, detail="Resolution cannot precede first response")
        fields: dict[str, Any] = {
            "resolved_at": occurred_at,
            "state": "resolved",
            "updated_at": occurred_at,
        }
        if current["first_responded_at"] is None:
            fields["first_responded_at"] = occurred_at
        updated = db.update_ticket(conn, current["id"], **fields)
        db.add_event(
            conn,
            ticket_id=current["id"],
            event_type="resolved",
            source=source,
            payload=payload,
            created_at=occurred_at,
        )
        return updated

    def apply_priority_changed(
        conn,
        ticket: dict[str, Any],
        payload: WebhookPayload,
        occurred_at: datetime,
    ) -> dict[str, Any]:
        if not payload.priority:
            raise HTTPException(status_code=422, detail="priority_changed events require priority")
        current = db.get_ticket(conn, ticket["id"]) or ticket
        if current["priority"] == payload.priority:
            return current
        updated = db.update_ticket(
            conn,
            current["id"],
            priority=payload.priority,
            updated_at=occurred_at,
        )
        db.add_event(
            conn,
            ticket_id=current["id"],
            event_type="priority_changed",
            source="webhook",
            payload=payload.model_dump(mode="json"),
            created_at=occurred_at,
        )
        return updated

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse)
    def dashboard() -> FileResponse:
        index = STATIC_DIR / "index.html"
        if not index.exists():
            raise HTTPException(status_code=500, detail="Dashboard is not installed")
        return FileResponse(index)

    @app.post("/api/webhooks/tickets")
    async def ingest_webhook(request: Request) -> dict[str, Any]:
        body = await request.body()
        secret = os.environ.get("SLA_WEBHOOK_SECRET", "").strip()
        if secret:
            signature = request.headers.get("X-SLA-Signature")
            if not verify_webhook_signature(secret, body, signature):
                raise HTTPException(status_code=401, detail="Invalid webhook signature")
        try:
            payload = WebhookPayload.model_validate_json(body)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        created = False
        with db.session(resolved_db_path, immediate=True) as conn:
            occurred_at = payload.occurred_at or now()
            if payload.event == "created":
                ticket, created = apply_created(conn, payload, occurred_at)
            else:
                ticket = db.get_ticket_by_external_id(conn, payload.external_id)
                if ticket is None:
                    raise HTTPException(status_code=404, detail="Ticket not found")
                if payload.event == "responded":
                    ticket = apply_responded(
                        conn,
                        ticket,
                        occurred_at,
                        "webhook",
                        payload.model_dump(mode="json"),
                    )
                elif payload.event == "resolved":
                    ticket = apply_resolved(
                        conn,
                        ticket,
                        occurred_at,
                        "webhook",
                        payload.model_dump(mode="json"),
                    )
                else:
                    ticket = apply_priority_changed(conn, ticket, payload, occurred_at)
            snapshot = snapshot_before_commit(ticket, now())
        return {
            "created": created,
            "idempotent": payload.event == "created" and not created,
            "ticket": serialize_ticket(ticket, snapshot),
        }

    @app.get("/api/tickets")
    def list_tickets(
        priority: str | None = Query(default=None),
        sla_status: str | None = Query(default=None),
        state: str | None = Query(default=None),
        q: str | None = Query(default=None),
    ) -> dict[str, Any]:
        if priority is not None and priority not in PRIORITIES:
            raise HTTPException(status_code=422, detail="Invalid priority")
        if sla_status is not None and sla_status not in SLA_STATUSES:
            raise HTTPException(status_code=422, detail="Invalid sla_status")
        if state is not None and state not in TICKET_STATES:
            raise HTTPException(status_code=422, detail="Invalid state")

        tickets = load_serialized_tickets()
        if priority:
            tickets = [ticket for ticket in tickets if ticket["priority"] == priority]
        if sla_status:
            tickets = [ticket for ticket in tickets if ticket["sla"]["status"] == sla_status]
        if state:
            tickets = [ticket for ticket in tickets if ticket["state"] == state]
        if q:
            tickets = [ticket for ticket in tickets if _matches_query(ticket, q.strip())]
        return {"tickets": tickets, "count": len(tickets)}

    @app.get("/api/tickets/{ticket_id}")
    def ticket_detail(ticket_id: int) -> dict[str, Any]:
        ticket = get_ticket_or_404(ticket_id)
        current = now()
        snapshot = snapshot_for(ticket, current)
        with db.session(resolved_db_path) as conn:
            events = db.list_events(conn, ticket_id)
        return {
            "ticket": serialize_ticket(ticket, snapshot),
            "events": [serialize_event(event) for event in events],
            "sla": snapshot.to_dict(),
        }

    @app.post("/api/tickets/{ticket_id}/respond")
    def respond_ticket(ticket_id: int, payload: ActionPayload | None = None) -> dict[str, Any]:
        payload = payload or ActionPayload()
        with db.session(resolved_db_path, immediate=True) as conn:
            occurred_at = payload.occurred_at or now()
            ticket = db.get_ticket(conn, ticket_id)
            if ticket is None:
                raise HTTPException(status_code=404, detail="Ticket not found")
            ticket = apply_responded(
                conn,
                ticket,
                occurred_at,
                "api",
                payload.model_dump(mode="json"),
            )
            snapshot = snapshot_before_commit(ticket, now())
        return {"ticket": serialize_ticket(ticket, snapshot)}

    @app.post("/api/tickets/{ticket_id}/resolve")
    def resolve_ticket(ticket_id: int, payload: ActionPayload | None = None) -> dict[str, Any]:
        payload = payload or ActionPayload()
        with db.session(resolved_db_path, immediate=True) as conn:
            occurred_at = payload.occurred_at or now()
            ticket = db.get_ticket(conn, ticket_id)
            if ticket is None:
                raise HTTPException(status_code=404, detail="Ticket not found")
            ticket = apply_resolved(
                conn,
                ticket,
                occurred_at,
                "api",
                payload.model_dump(mode="json"),
            )
            snapshot = snapshot_before_commit(ticket, now())
        return {"ticket": serialize_ticket(ticket, snapshot)}

    @app.get("/api/summary")
    def summary() -> dict[str, Any]:
        tickets = load_serialized_tickets()
        payload = build_summary(tickets)
        payload["generated_at"] = isoformat_utc(now())
        return payload

    @app.get("/api/export/summary.md")
    def export_summary() -> PlainTextResponse:
        tickets = load_serialized_tickets()
        generated_at = now()
        markdown = render_summary_markdown(
            generated_at=generated_at,
            tickets=tickets,
            summary=build_summary(tickets),
        )
        return PlainTextResponse(
            markdown,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=sla-shift-handoff.md"},
        )

    @app.post("/api/demo/seed")
    def seed_demo() -> dict[str, Any]:
        if not demo_seed_enabled():
            raise HTTPException(status_code=403, detail=DEMO_SEED_DISABLED_DETAIL)
        current = now()
        samples = sample_tickets(current)
        with db.session(resolved_db_path, immediate=True) as conn:
            db.reset_all(conn)
            for sample in samples:
                ticket = db.insert_ticket(
                    conn,
                    external_id=sample["external_id"],
                    title=sample["title"],
                    description=sample["description"],
                    priority=sample["priority"],
                    sla_mode=sample["sla_mode"],
                    customer=sample["customer"],
                    assignee=sample["assignee"],
                    created_at=sample["created_at"],
                )
                db.add_event(
                    conn,
                    ticket_id=ticket["id"],
                    event_type="created",
                    source="demo",
                    payload={"external_id": sample["external_id"]},
                    created_at=sample["created_at"],
                )
                updates: dict[str, Any] = {}
                if sample["first_responded_at"] is not None:
                    updates["first_responded_at"] = sample["first_responded_at"]
                    updates["state"] = "responded"
                    db.add_event(
                        conn,
                        ticket_id=ticket["id"],
                        event_type="responded",
                        source="demo",
                        payload={"external_id": sample["external_id"]},
                        created_at=sample["first_responded_at"],
                    )
                if sample["resolved_at"] is not None:
                    updates["resolved_at"] = sample["resolved_at"]
                    updates["state"] = "resolved"
                    if sample["first_responded_at"] is None:
                        updates["first_responded_at"] = sample["resolved_at"]
                    db.add_event(
                        conn,
                        ticket_id=ticket["id"],
                        event_type="resolved",
                        source="demo",
                        payload={"external_id": sample["external_id"]},
                        created_at=sample["resolved_at"],
                    )
                if updates:
                    updates["updated_at"] = sample["resolved_at"] or sample["first_responded_at"]
                    db.update_ticket(conn, ticket["id"], **updates)
        tickets = load_serialized_tickets()
        return {"seeded": len(samples), "summary": build_summary(tickets)}

    return app


app = create_app()


def run() -> None:
    import uvicorn

    uvicorn.run(
        "sla_breach_radar.app:app",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8000")),
        reload=False,
    )
