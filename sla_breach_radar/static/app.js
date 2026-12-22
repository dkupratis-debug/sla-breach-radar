const rowsEl = document.getElementById("ticket-rows");
const statusEl = document.getElementById("status-line");

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function statusLabel(status) {
  return {
    breached: "Breached",
    at_risk: "At risk",
    on_track: "On track",
    met: "Met",
  }[status] || status;
}

function formatRemaining(ticket) {
  const remaining = ticket.sla.remaining_minutes;
  if (ticket.sla.status === "met") {
    return "Met";
  }
  if (remaining < 0) {
    return `${Math.abs(remaining)} min overdue`;
  }
  return `${remaining} min left`;
}

function queryString() {
  const params = new URLSearchParams();
  const priority = document.getElementById("filter-priority").value;
  const status = document.getElementById("filter-status").value;
  const q = document.getElementById("filter-q").value.trim();
  if (priority) params.set("priority", priority);
  if (status) params.set("sla_status", status);
  if (q) params.set("q", q);
  const encoded = params.toString();
  return encoded ? `?${encoded}` : "";
}

function errorDetail(raw, status) {
  if (!raw) {
    return `Request failed: ${status}`;
  }
  try {
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed.detail === "string" && parsed.detail.trim()) {
      return parsed.detail;
    }
  } catch {
    // Keep the raw response body when it is not JSON.
  }
  return raw;
}

async function fetchJson(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(errorDetail(detail, response.status));
  }
  return response.json();
}

function renderSummary(summary) {
  document.getElementById("kpi-breached").textContent = summary.by_status.breached;
  document.getElementById("kpi-at-risk").textContent = summary.by_status.at_risk;
  document.getElementById("kpi-on-track").textContent = summary.by_status.on_track;
  document.getElementById("kpi-met").textContent = summary.by_status.met;
  document.getElementById("kpi-total").textContent = summary.total;
}

function renderTickets(tickets) {
  if (!tickets.length) {
    rowsEl.innerHTML = `<tr><td colspan="7" class="empty">No tickets match the current filters.</td></tr>`;
    return;
  }
  rowsEl.innerHTML = tickets
    .map((ticket) => {
      const canRespond = ticket.state === "open";
      const canResolve = ticket.state !== "resolved";
      return `
        <tr>
          <td data-label="Ticket">
            <div class="ticket-id">${escapeHtml(ticket.external_id)}</div>
            <div class="ticket-title">${escapeHtml(ticket.title)}</div>
            <div class="ticket-title">${escapeHtml(ticket.customer || "—")} · ${escapeHtml(ticket.sla_mode)}</div>
          </td>
          <td data-label="Priority">${escapeHtml(ticket.priority)}</td>
          <td data-label="SLA"><span class="badge ${escapeHtml(ticket.sla.status)}">${escapeHtml(statusLabel(ticket.sla.status))}</span></td>
          <td data-label="State">${escapeHtml(ticket.state)}</td>
          <td data-label="Remaining">${escapeHtml(formatRemaining(ticket))}</td>
          <td class="reason" data-label="Escalation reason">${escapeHtml(ticket.sla.escalation_reason)}</td>
          <td data-label="Actions">
            <div class="row-actions">
              <button type="button" data-action="respond" data-id="${ticket.id}" ${canRespond ? "" : "disabled"}>Respond</button>
              <button type="button" data-action="resolve" data-id="${ticket.id}" ${canResolve ? "" : "disabled"}>Resolve</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

async function refresh() {
  statusEl.textContent = "Refreshing queue…";
  try {
    const [summary, listing] = await Promise.all([
      fetchJson("/api/summary"),
      fetchJson(`/api/tickets${queryString()}`),
    ]);
    renderSummary(summary);
    renderTickets(listing.tickets);
    statusEl.textContent = `${listing.count} ticket${listing.count === 1 ? "" : "s"} shown · generated ${summary.generated_at}`;
  } catch (error) {
    statusEl.textContent = `Unable to load tickets: ${error.message}`;
  }
}

async function seedTickets() {
  statusEl.textContent = "Seeding fictional sample tickets…";
  try {
    await fetchJson("/api/demo/seed", { method: "POST" });
  } catch (error) {
    statusEl.textContent = error.message;
    return;
  }
  await refresh();
}

async function mutateTicket(id, action) {
  await fetchJson(`/api/tickets/${id}/${action}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
  await refresh();
}

document.getElementById("seed-btn").addEventListener("click", () => {
  seedTickets().catch((error) => {
    statusEl.textContent = error.message;
  });
});

document.getElementById("refresh-btn").addEventListener("click", () => {
  refresh();
});

document.getElementById("filter-priority").addEventListener("change", refresh);
document.getElementById("filter-status").addEventListener("change", refresh);
document.getElementById("filter-q").addEventListener("input", () => {
  window.clearTimeout(window.__slaSearchTimer);
  window.__slaSearchTimer = window.setTimeout(refresh, 200);
});

rowsEl.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  mutateTicket(button.dataset.id, button.dataset.action).catch((error) => {
    statusEl.textContent = error.message;
  });
});

refresh();
