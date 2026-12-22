"""Fictional sample tickets covering breached, at-risk, on-track, and met states."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sla_breach_radar.sla import ensure_utc


def sample_tickets(now: datetime) -> list[dict[str, Any]]:
    """Return deterministic demo tickets relative to ``now``.

    All customers, people, and incidents are fictional and intended only for
    local demos and portfolio review.
    """
    now = ensure_utc(now)
    return [
        {
            "external_id": "NW-1001",
            "title": "Checkout API returning 500s in eu-west",
            "description": (
                "Fictional incident: Northwind Analytics reports checkout failures "
                "after a cache node restart. No first response yet."
            ),
            "priority": "P1",
            "sla_mode": "24x7",
            "customer": "Northwind Analytics",
            "assignee": "Riley Chen",
            "created_at": now - timedelta(minutes=92),
            "first_responded_at": None,
            "resolved_at": None,
            "events": ["created"],
        },
        {
            "external_id": "NW-1002",
            "title": "Payment webhook retries exhausted",
            "description": (
                "Fictional incident: payment confirmation webhooks are retrying "
                "and approaching the P1 first-response target."
            ),
            "priority": "P1",
            "sla_mode": "24x7",
            "customer": "Northwind Analytics",
            "assignee": "Riley Chen",
            "created_at": now - timedelta(minutes=12),
            "first_responded_at": None,
            "resolved_at": None,
            "events": ["created"],
        },
        {
            "external_id": "CR-2044",
            "title": "SSO login loop after certificate rotation",
            "description": (
                "Fictional incident: Contoso Retail users bounce between the IdP "
                "and the app after a scheduled certificate rotation."
            ),
            "priority": "P2",
            "sla_mode": "24x7",
            "customer": "Contoso Retail",
            "assignee": "Morgan Patel",
            "created_at": now - timedelta(minutes=50),
            "first_responded_at": None,
            "resolved_at": None,
            "events": ["created"],
        },
        {
            "external_id": "CR-2045",
            "title": "Invoice PDF export missing tax lines",
            "description": (
                "Fictional incident: exported invoices omit VAT rows for EU shops. "
                "First response recorded; resolution still in progress."
            ),
            "priority": "P2",
            "sla_mode": "24x7",
            "customer": "Contoso Retail",
            "assignee": "Morgan Patel",
            "created_at": now - timedelta(hours=3),
            "first_responded_at": now - timedelta(hours=2, minutes=20),
            "resolved_at": None,
            "events": ["created", "responded"],
        },
        {
            "external_id": "FL-3100",
            "title": "Warehouse scan latency above 2 seconds",
            "description": (
                "Fictional incident: Fabrikam Logistics handheld scanners are slow "
                "during the morning pick wave."
            ),
            "priority": "P3",
            "sla_mode": "24x7",
            "customer": "Fabrikam Logistics",
            "assignee": "Avery Brooks",
            "created_at": now - timedelta(hours=2),
            "first_responded_at": None,
            "resolved_at": None,
            "events": ["created"],
        },
        {
            "external_id": "FL-3101",
            "title": "ASN import rejected duplicate carton IDs",
            "description": (
                "Fictional incident: inbound ASN file failed validation. "
                "Responded and resolved inside P3 targets."
            ),
            "priority": "P3",
            "sla_mode": "24x7",
            "customer": "Fabrikam Logistics",
            "assignee": "Avery Brooks",
            "created_at": now - timedelta(hours=10),
            "first_responded_at": now - timedelta(hours=8),
            "resolved_at": now - timedelta(hours=4),
            "events": ["created", "responded", "resolved"],
        },
        {
            "external_id": "AW-4102",
            "title": "Clinic appointment reminder emails delayed",
            "description": (
                "Fictional incident: Adventure Works Health reminder mail lagged "
                "by 40 minutes. Closed within P4 targets."
            ),
            "priority": "P4",
            "sla_mode": "24x7",
            "customer": "Adventure Works Health",
            "assignee": "Jordan Hale",
            "created_at": now - timedelta(hours=30),
            "first_responded_at": now - timedelta(hours=18),
            "resolved_at": now - timedelta(hours=6),
            "events": ["created", "responded", "resolved"],
        },
        {
            "external_id": "TT-5201",
            "title": "Catalog search synonyms not applied",
            "description": (
                "Fictional incident: Tailspin Toys search ignores configured "
                "synonyms. Tracked on a business-hours clock."
            ),
            "priority": "P3",
            "sla_mode": "business_hours",
            "customer": "Tailspin Toys",
            "assignee": "Casey Nguyen",
            "created_at": now - timedelta(hours=1),
            "first_responded_at": None,
            "resolved_at": None,
            "events": ["created"],
        },
        {
            "external_id": "TT-5202",
            "title": "Gift-wrap SKU missing from packing slips",
            "description": (
                "Fictional incident: packing slips omitted the gift-wrap line. "
                "Resolved after the P4 first-response window."
            ),
            "priority": "P4",
            "sla_mode": "24x7",
            "customer": "Tailspin Toys",
            "assignee": "Casey Nguyen",
            "created_at": now - timedelta(hours=80),
            "first_responded_at": now - timedelta(hours=50),
            "resolved_at": now - timedelta(hours=10),
            "events": ["created", "responded", "resolved"],
        },
        {
            "external_id": "AW-4103",
            "title": "Patient portal password reset emails bouncing",
            "description": (
                "Fictional incident: password reset mail is bouncing for a subset "
                "of Adventure Works Health clinic staff."
            ),
            "priority": "P2",
            "sla_mode": "business_hours",
            "customer": "Adventure Works Health",
            "assignee": "Jordan Hale",
            "created_at": now - timedelta(minutes=20),
            "first_responded_at": now - timedelta(minutes=8),
            "resolved_at": None,
            "events": ["created", "responded"],
        },
    ]
