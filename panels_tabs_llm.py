"""Billing · LLM Costs tab (billing spec K.3, 2026-12-12).

The user's own model calls exactly as the gateway recorded and charged them -- the same rows the admin sees and the
money moved by (GET /v1/internal/billing/llm-usage, filtered to this user). One form on every surface: fresh input,
cache read, cache write, output, cost in credits; cut by day, task or model; the service part (judges, checks,
memory, routing) on its own line -- the price of ICNLI's quality, never hidden.
"""
from __future__ import annotations

from imperal_sdk import ui

from panels_tabs_helpers import _period_selector

# The gateway's service purposes (app/billing/llm_calls.py SERVICE_PURPOSES): their rows are the service line.
SERVICE_PURPOSES = frozenset({"judge", "entry", "compaction", "repo_memory", "suggestions", "narration", "routing",
                              "step_reclassify", "tool_picker", "action_narrator", "chain_narrative", "navigate",
                              "consent"})
CUTS = {"day": ("By day", "Day (UTC)"), "purpose": ("By task", "Task"), "model": ("By model", "Model")}
PERIOD_DAYS = {"today": 1, "7d": 7, "30d": 30, "all": 92}


def _k(n) -> str:
    """3100 -> "3.1k", 12000 -> "12k", 2_400_000 -> "2.4M" (the desktop and the terminal say it the same way)."""
    n = int(n or 0)
    one = lambda x: f"{x:.1f}".rstrip("0").rstrip(".")  # noqa: E731
    if n >= 1_000_000:
        return f"{one(n / 1_000_000)}M"
    if n >= 1_000:
        return f"{one(n / 1_000)}k"
    return str(n)


def split_line(t: dict) -> str:
    """PURE. "in 3.1k · cache 12k · write 0 · out 100 · 71 credits" -- the K.3 form."""
    return (f"in {_k(t.get('fresh_in'))} · cache {_k(t.get('cache_read'))} · write {_k(t.get('cache_write'))} · "
            f"out {_k(t.get('out'))} · {int(t.get('credits') or 0):,} credits")


def rows_of(usage: dict | None, cut: str) -> list[dict]:
    """PURE. One plain-string row per key (DataTable cells are strings); system models are shown as Imperal AI."""
    out = []
    items = (usage or {}).get("items") or []
    if cut == "model":
        grouped: dict[str, dict[str, int]] = {}
        order: list[str] = []
        for it in items:
            raw_key = it.get("key") or "(none)"
            display_key = raw_key if it.get("byollm") else "Imperal AI"
            if display_key not in grouped:
                grouped[display_key] = {
                    "calls": 0, "fresh_in": 0, "cache_read": 0, "cache_write": 0, "out": 0, "credits": 0,
                }
                order.append(display_key)
            acc = grouped[display_key]
            for f in acc:
                acc[f] += int(it.get(f) or 0)
        items = [{"key": k, **grouped[k]} for k in order]
    if cut != "day":
        items = sorted(items, key=lambda i: -int(i.get("credits") or 0))
    for it in items:
        key = it.get("key") or "(none)"
        if cut == "purpose" and key in SERVICE_PURPOSES:
            key = f"{key} (service)"
        out.append({"key": key, "calls": f"{int(it.get('calls') or 0):,}", "in": _k(it.get("fresh_in")),
                    "cache": _k(it.get("cache_read")), "write": _k(it.get("cache_write")), "out": _k(it.get("out")),
                    "credits": f"{int(it.get('credits') or 0):,}"})
    return out


def service_part(by_purpose: dict | None) -> dict:
    """PURE. The service purposes summed: what ICNLI's checks cost, shown apart from the work."""
    t = {"calls": 0, "fresh_in": 0, "cache_read": 0, "cache_write": 0, "out": 0, "credits": 0}
    for it in (by_purpose or {}).get("items") or []:
        if (it.get("key") or "") in SERVICE_PURPOSES:
            for f in t:
                t[f] += int(it.get(f) or 0)
    return t


def _cut_selector(current: str, period: str):
    return ui.Stack(direction="h", gap=1, children=[
        ui.Button(label, size="sm", variant="primary" if current == c else "ghost",
                  on_click=ui.Call("__panel__dashboard", section="analytics", tab="llm_costs", period=period,
                                   view="", event_id="", app_id="", filter_type=c))
        for c, (label, _) in CUTS.items()])


async def _build_llm_costs(user_id: str, period: str = "7d", cut: str = "day", **_ignored) -> object:
    """Render the LLM Costs tab from the recorded calls (K.3)."""
    from queries_llm_usage import get_llm_usage
    cut = cut if cut in CUTS else "day"
    days = PERIOD_DAYS.get(period, 7)
    usage = await get_llm_usage(user_id, days, cut)
    by_purpose = usage if cut == "purpose" else await get_llm_usage(user_id, days, "purpose")
    head = [_period_selector(period, "llm_costs"), _cut_selector(cut, period)]
    if usage is None:
        return ui.Stack(children=head + [ui.Alert(
            title="Model usage not readable now",
            message="The gateway's call records could not be read -- no figures are shown rather than guessed ones.",
            type="warning")], gap=2)
    total = usage.get("total") or {}
    service = service_part(by_purpose)
    work = {f: int(total.get(f) or 0) - service[f] for f in service}
    summary = ui.Card(title="Model calls, " + ("today" if days == 1 else f"last {days} days"), content=ui.Stack(
        children=[
            ui.Text("Total: " + split_line(total), variant="body"),
            ui.Text("Work: " + split_line(work), variant="caption"),
            ui.Text("Service (judges, checks, memory, routing): " + split_line(service), variant="caption"),
            ui.Text("The same records your balance was charged by. in = fresh input, cache = read from the "
                    "provider's cache, write = written to it, out = output.", variant="caption"),
        ], gap=1))
    rows = rows_of(usage, cut)
    table = ui.DataTable(columns=[
        {"key": "key", "label": CUTS[cut][1]}, {"key": "calls", "label": "Calls"}, {"key": "in", "label": "In"},
        {"key": "cache", "label": "Cache"}, {"key": "write", "label": "Write"}, {"key": "out", "label": "Out"},
        {"key": "credits", "label": "Credits"}], rows=rows) if rows else ui.Alert(
        title="No model calls", message="No calls were recorded in this period.", type="info")
    return ui.Stack(children=head + [summary, table], gap=2)
