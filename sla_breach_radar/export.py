"""Markdown shift-handoff and escalation report."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sla_breach_radar.sla import isoformat_utc


def render_summary_markdown(
    *,
    generated_at: datetime,
    tickets: list[dict[str, Any]],
    summary: dict[str, Any],
) -> str:
    lines = [
        "# SLA Breach Radar — Shift Handoff",
        "",
        f"Generated at: `{isoformat_utc(generated_at)}`",
        "",
        "All tickets in this report are fictional sample or local demo data unless",
        "your environment has ingested real webhook traffic.",
        "",
        "## Counts by SLA status",
        "",
        f"- Breached: **{summary['by_status'].get('breached', 0)}**",
        f"- At risk: **{summary['by_status'].get('at_risk', 0)}**",
        f"- On track: **{summary['by_status'].get('on_track', 0)}**",
        f"- Met: **{summary['by_status'].get('met', 0)}**",
        f"- Total: **{summary['total']}**",
        "",
        "## Counts by priority",
        "",
    ]
    for priority in ("P1", "P2", "P3", "P4"):
        bucket = summary["by_priority"].get(priority, {})
        lines.append(
            f"- {priority}: {bucket.get('total', 0)} total "
            f"(breached {bucket.get('breached', 0)}, "
            f"at risk {bucket.get('at_risk', 0)}, "
            f"on track {bucket.get('on_track', 0)}, "
            f"met {bucket.get('met', 0)})"
        )

    escalations = [
        ticket
        for ticket in tickets
        if ticket["sla"]["status"] in {"breached", "at_risk"}
    ]
    lines.extend(["", "## Escalations", ""])
    if not escalations:
        lines.append("No breached or at-risk tickets.")
    else:
        for ticket in escalations:
            sla = ticket["sla"]
            lines.extend(
                [
                    f"### {ticket['external_id']} · {ticket['priority']} · {sla['status']}",
                    "",
                    f"- Title: {ticket['title']}",
                    f"- Customer: {ticket['customer'] or '—'}",
                    f"- Assignee: {ticket['assignee'] or '—'}",
                    f"- State: {ticket['state']}",
                    f"- Mode: {ticket['sla_mode']}",
                    f"- Remaining minutes: {sla['remaining_minutes']}",
                    f"- Next deadline: `{sla['next_deadline'] or '—'}`",
                    f"- Reason: {sla['escalation_reason']}",
                    "",
                ]
            )

    lines.extend(["## Full queue", ""])
    if not tickets:
        lines.append("No tickets.")
    else:
        lines.append("| ID | Priority | Status | State | Remaining (min) | Title |")
        lines.append("| --- | --- | --- | --- | ---: | --- |")
        for ticket in tickets:
            sla = ticket["sla"]
            title = ticket["title"].replace("|", "/")
            lines.append(
                f"| {ticket['external_id']} | {ticket['priority']} | {sla['status']} | "
                f"{ticket['state']} | {sla['remaining_minutes']} | {title} |"
            )
    lines.append("")
    return "\n".join(lines)
