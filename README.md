# SLA Breach Radar

[![CI](https://github.com/dkupratis-debug/sla-breach-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/dkupratis-debug/sla-breach-radar/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

FastAPI + SQLite ticket SLA tracker and escalation monitor for Support Engineering and Software Engineering portfolio review. The service ingests ticket webhooks, applies a deterministic SLA policy, persists an audit trail, and serves a self-contained dashboard plus a Markdown shift-handoff report.

All sample customers, assignees, and incidents in this repository are fictional.

## Demo

![SLA Breach Radar dashboard showing fictional P1–P4 tickets, SLA summary counts, priority and status filters, ticket response, idempotent webhook ingestion, and the Markdown shift-handoff export](assets/demo.gif)

Recorded from the local FastAPI app on `127.0.0.1` with fictional demo tickets. For reduced-motion viewing, open the [static poster](assets/demo-poster.png).

## Architecture

```
Webhook / REST client
        │
        ▼
 FastAPI (`sla_breach_radar/app.py`)
        │
        ├── SLA policy engine (`sla.py`)  → deadlines, state, escalation reason
        ├── SQLite persistence (`db.py`)  → tickets + ticket_events
        ├── Markdown export (`export.py`) → daily shift handoff
        └── Dashboard (`static/`)         → HTML/CSS/vanilla JS, no CDN
```

- SLA status is computed at read time from stored timestamps, so the queue stays current without a background worker.
- Webhook ingestion is idempotent on `external_id`. Duplicate `created` deliveries return the existing ticket.
- `SLA_RADAR_DB_PATH` selects the SQLite file (default `./sla_radar.db`) so tests can isolate state.
- `SLA_WEBHOOK_SECRET` enables `X-SLA-Signature` HMAC-SHA256 verification. Local demo mode runs without a secret.
- `POST /api/demo/seed` is disabled by default. Set `SLA_ENABLE_DEMO_SEED=true` to allow local demo seeding.

## SLA policy

| Priority | First response | Resolution |
| --- | --- | --- |
| P1 | 15 minutes | 4 hours |
| P2 | 1 hour | 8 hours |
| P3 | 4 hours | 24 hours |
| P4 | 24 hours | 72 hours |

Clock modes:

- `24x7` — wall-clock minutes in UTC
- `business_hours` — Monday–Friday 09:00–17:00 UTC only

SLA states:

- `on_track` — active clock has more than 25% of its target remaining
- `at_risk` — active clock has 25% or less remaining and the deadline has not passed
- `breached` — a first-response or resolution deadline was missed
- `met` — ticket is resolved and both clocks finished inside target

Each ticket includes remaining/overdue minutes, the next deadline timestamp, and a plain-English `escalation_reason`.

Risk thresholds use unrounded time; displayed minutes are rounded. Within each status,
the queue and handoff report put the earliest actual deadline first, including when
business-hours and 24x7 tickets share the queue.
Elapsed business time counts complete weeks and partial days arithmetically, so
old tickets do not require a loop through every elapsed day.

Event timestamps normalize to UTC. A new response cannot precede creation, and a new
resolution cannot precede creation or the first response. Equal instants are valid;
repeated actions preserve their original timestamps. Dates whose UTC conversion or
SLA deadlines exceed the supported date range return HTTP 422 without saving a
ticket change or audit event. This validation does not repair pre-existing invalid data.

## Quickstart

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
export SLA_ENABLE_DEMO_SEED=true
uvicorn sla_breach_radar.app:app --reload --host 0.0.0.0 --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) and click **Seed Sample Tickets**.
Demo seeding stays disabled until `SLA_ENABLE_DEMO_SEED` is set to `1`, `true`, or `yes`.

Optional environment variables:

```bash
export SLA_RADAR_DB_PATH=./sla_radar.db
export SLA_WEBHOOK_SECRET=replace-me
export SLA_ENABLE_DEMO_SEED=true
```

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Liveness |
| `GET` | `/` | Dashboard |
| `POST` | `/api/webhooks/tickets` | Ingest created / responded / resolved / priority_changed |
| `GET` | `/api/tickets` | Filter by `priority`, `sla_status`, `state`, `q` |
| `GET` | `/api/tickets/{ticket_id}` | Detail, SLA breakdown, event audit trail |
| `POST` | `/api/tickets/{ticket_id}/respond` | Record first response |
| `POST` | `/api/tickets/{ticket_id}/resolve` | Resolve a ticket |
| `GET` | `/api/summary` | Counts by status/priority plus top escalations |
| `GET` | `/api/export/summary.md` | Markdown shift-handoff report |
| `POST` | `/api/demo/seed` | Reset and load fictional sample tickets (`SLA_ENABLE_DEMO_SEED=true` required; disabled by default) |

### Create a ticket

```bash
curl -s http://127.0.0.1:8000/api/webhooks/tickets \
  -H 'Content-Type: application/json' \
  -d '{
    "event": "created",
    "external_id": "NW-1001",
    "title": "Checkout API returning 500s in eu-west",
    "priority": "P1",
    "sla_mode": "24x7",
    "customer": "Northwind Analytics",
    "assignee": "Riley Chen"
  }'
```

### Sign a webhook

When `SLA_WEBHOOK_SECRET` is set, send `X-SLA-Signature: sha256=<hex>` where the hex digest is HMAC-SHA256 of the raw request body.

```bash
BODY='{"event":"created","external_id":"NW-1001","title":"Checkout API returning 500s in eu-west","priority":"P1"}'
SIG=$(python - <<'PY'
import hashlib, hmac, os
body = os.environ["BODY"].encode()
secret = os.environ["SLA_WEBHOOK_SECRET"].encode()
print(hmac.new(secret, body, hashlib.sha256).hexdigest())
PY
)
curl -s http://127.0.0.1:8000/api/webhooks/tickets \
  -H "Content-Type: application/json" \
  -H "X-SLA-Signature: sha256=${SIG}" \
  -d "${BODY}"
```

### Record response and resolution

```bash
curl -s -X POST http://127.0.0.1:8000/api/tickets/1/respond -H 'Content-Type: application/json' -d '{}'
curl -s -X POST http://127.0.0.1:8000/api/tickets/1/resolve -H 'Content-Type: application/json' -d '{}'
```

## Tests

```bash
ruff check .
pytest -v
```

The suite covers SLA math (24x7 and business-hours boundaries, weekends, after-hours), webhook ingestion, idempotency, optional HMAC verification, state transitions, Markdown export, SQLite persistence, and a dashboard smoke test.

## License

MIT. See [LICENSE](LICENSE).
