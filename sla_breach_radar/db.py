"""SQLite persistence for tickets and the event audit trail."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sla_breach_radar.sla import isoformat_utc, parse_datetime

DEFAULT_DB_PATH = "./sla_radar.db"
BUSY_TIMEOUT_MS = 5000

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL,
    state TEXT NOT NULL,
    sla_mode TEXT NOT NULL,
    customer TEXT NOT NULL DEFAULT '',
    assignee TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    first_responded_at TEXT,
    resolved_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ticket_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    source TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (ticket_id) REFERENCES tickets(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_tickets_priority ON tickets(priority);
CREATE INDEX IF NOT EXISTS idx_tickets_state ON tickets(state);
CREATE INDEX IF NOT EXISTS idx_ticket_events_ticket_id ON ticket_events(ticket_id);
"""


def get_db_path(override: str | None = None) -> str:
    if override:
        return override
    return os.environ.get("SLA_RADAR_DB_PATH", DEFAULT_DB_PATH)


def _ensure_parent(path: str) -> None:
    parent = Path(path).expanduser().resolve().parent
    parent.mkdir(parents=True, exist_ok=True)


def connect(db_path: str | None = None) -> sqlite3.Connection:
    path = get_db_path(db_path)
    if path != ":memory:":
        _ensure_parent(path)
    conn = sqlite3.connect(
        path,
        check_same_thread=False,
        timeout=BUSY_TIMEOUT_MS / 1000,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    return conn


def init_db(db_path: str | None = None) -> None:
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)
        conn.commit()


@contextmanager
def session(
    db_path: str | None = None,
    *,
    immediate: bool = False,
) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        if immediate:
            # Autocommit mode so BEGIN IMMEDIATE / COMMIT / ROLLBACK are explicit.
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        if immediate:
            conn.execute("COMMIT")
        else:
            conn.commit()
    except Exception:
        if immediate:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        else:
            conn.rollback()
        raise
    finally:
        conn.close()


def _row_to_ticket(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "external_id": row["external_id"],
        "title": row["title"],
        "description": row["description"],
        "priority": row["priority"],
        "state": row["state"],
        "sla_mode": row["sla_mode"],
        "customer": row["customer"],
        "assignee": row["assignee"],
        "created_at": parse_datetime(row["created_at"]),
        "first_responded_at": parse_datetime(row["first_responded_at"]),
        "resolved_at": parse_datetime(row["resolved_at"]),
        "updated_at": parse_datetime(row["updated_at"]),
    }


def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    payload = json.loads(row["payload"] or "{}")
    return {
        "id": row["id"],
        "ticket_id": row["ticket_id"],
        "event_type": row["event_type"],
        "source": row["source"],
        "payload": payload,
        "created_at": parse_datetime(row["created_at"]),
    }


def get_ticket(conn: sqlite3.Connection, ticket_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
    return _row_to_ticket(row) if row else None


def get_ticket_by_external_id(conn: sqlite3.Connection, external_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM tickets WHERE external_id = ?",
        (external_id,),
    ).fetchone()
    return _row_to_ticket(row) if row else None


def list_tickets(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM tickets ORDER BY id ASC").fetchall()
    return [_row_to_ticket(row) for row in rows]


def list_events(conn: sqlite3.Connection, ticket_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM ticket_events WHERE ticket_id = ? ORDER BY id ASC",
        (ticket_id,),
    ).fetchall()
    return [_row_to_event(row) for row in rows]


def insert_ticket(
    conn: sqlite3.Connection,
    *,
    external_id: str,
    title: str,
    description: str,
    priority: str,
    sla_mode: str,
    customer: str,
    assignee: str,
    created_at: datetime,
) -> dict[str, Any]:
    now = isoformat_utc(created_at)
    cursor = conn.execute(
        """
        INSERT INTO tickets (
            external_id, title, description, priority, state, sla_mode,
            customer, assignee, created_at, first_responded_at, resolved_at, updated_at
        ) VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?, NULL, NULL, ?)
        """,
        (
            external_id,
            title,
            description,
            priority,
            sla_mode,
            customer,
            assignee,
            now,
            now,
        ),
    )
    ticket = get_ticket(conn, int(cursor.lastrowid))
    assert ticket is not None
    return ticket


def update_ticket(conn: sqlite3.Connection, ticket_id: int, **fields: Any) -> dict[str, Any]:
    if not fields:
        ticket = get_ticket(conn, ticket_id)
        assert ticket is not None
        return ticket
    assignments = []
    values: list[Any] = []
    for key, value in fields.items():
        assignments.append(f"{key} = ?")
        if isinstance(value, datetime):
            values.append(isoformat_utc(value))
        else:
            values.append(value)
    values.append(ticket_id)
    conn.execute(
        f"UPDATE tickets SET {', '.join(assignments)} WHERE id = ?",
        values,
    )
    ticket = get_ticket(conn, ticket_id)
    assert ticket is not None
    return ticket


def add_event(
    conn: sqlite3.Connection,
    *,
    ticket_id: int,
    event_type: str,
    source: str,
    payload: dict[str, Any] | None = None,
    created_at: datetime | None = None,
) -> dict[str, Any]:
    stamp = created_at or datetime.now(UTC)
    cursor = conn.execute(
        """
        INSERT INTO ticket_events (ticket_id, event_type, source, payload, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            ticket_id,
            event_type,
            source,
            json.dumps(payload or {}, default=str),
            isoformat_utc(stamp),
        ),
    )
    row = conn.execute(
        "SELECT * FROM ticket_events WHERE id = ?",
        (int(cursor.lastrowid),),
    ).fetchone()
    return _row_to_event(row)


def reset_all(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM ticket_events")
    conn.execute("DELETE FROM tickets")
    sequence = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
    ).fetchone()
    if sequence:
        conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('tickets', 'ticket_events')")
