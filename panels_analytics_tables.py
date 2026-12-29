"""Billing · Analytics breakdown tables (category, extension/system, top turns).

Split from panels_analytics.py to stay cleanly under the 300-line validator
limit and use strictly R8-compliant ui.* keyword arguments.
"""
from __future__ import annotations

from typing import Any

from imperal_sdk import ui


def fmt_credits(n: int | float | None) -> str:
    return f"{int(n or 0):,}"


def fmt_signed(n: int | float | None) -> str:
    val = int(n or 0)
    if val > 0:
        return f"+{val:,}"
    if val < 0:
        return f"-{abs(val):,}"
    return "0"


def fmt_usd(val: float | int | None) -> str:
    num = float(val or 0.0)
    if num <= 0:
        return "-"
    if num < 0.01:
        return f"${num:.4f}"
    return f"${num:,.2f}"


def humanize_app(app_id: str) -> str:
    if not app_id or app_id == "-":
        return "Platform / System"
    mapping = {
        "__llm__": "AI Models (LLM)",
        "__coding__": "Coding Agent",
        "__system__": "Imperal Core",
        "__mcp__": "MCP / Code Frames",
    }
    if app_id in mapping:
        return mapping[app_id]
    return app_id.replace("imperal-ext-", "").replace("-", " ").replace("_", " ").title()


def build_category_breakdown(summary: dict | None, period: str) -> Any:
    if not isinstance(summary, dict):
        return ui.Card(
            title="Breakdown by Category",
            subtitle="Canonical ledger categories (click any row to inspect matching ledger entries)",
            content=ui.Alert(
                title="Category breakdown unavailable",
                message="Could not read /v1/billing/ledger/summary from the gateway right now.",
                type="warning",
            ),
        )

    items = summary.get("items") or []
    if not items:
        return ui.Card(
            title="Breakdown by Category",
            subtitle="Canonical ledger categories for this period",
            content=ui.Empty(message="No ledger activity recorded in this period", icon="PieChart"),
        )

    total_spent_abs = sum(abs(int(it.get("amount") or 0)) for it in items if int(it.get("amount") or 0) < 0)
    rows: list[dict[str, Any]] = []
    for it in items:
        amt = int(it.get("amount") or 0)
        key = str(it.get("key") or "")
        kind = str(it.get("kind") or "")
        label = str(it.get("label") or key or "Other")
        row_count = int(it.get("rows") or 0)
        calls = it.get("calls")
        cost_usd = it.get("cost_usd")
        share = (
            f"{(abs(amt) / total_spent_abs * 100):.1f}%"
            if amt < 0 and total_spent_abs > 0
            else ("Income" if amt > 0 else "-")
        )
        detail_parts = []
        if calls:
            detail_parts.append(f"{int(calls):,} calls")
        if cost_usd:
            detail_parts.append(fmt_usd(cost_usd))
        rows.append({
            "label": label,
            "kind": kind.replace("_", " ").title() if kind else "-",
            "rows": f"{row_count:,}",
            "amount": fmt_signed(amt),
            "share": share,
            "details": " · ".join(detail_parts) if detail_parts else "-",
            "filter_category": key,
        })

    table = ui.DataTable(
        columns=[
            ui.DataColumn(key="label", label="Category", width="34%"),
            ui.DataColumn(key="kind", label="Type", width="12%"),
            ui.DataColumn(key="rows", label="Entries", width="10%"),
            ui.DataColumn(key="amount", label="Credits", width="16%"),
            ui.DataColumn(key="share", label="Share", width="12%"),
            ui.DataColumn(key="details", label="Calls / USD", width="16%"),
        ],
        rows=rows,
        on_row_click=ui.Call(
            "__panel__dashboard",
            section="ledger", period=period, view="", entry_id="", cursor="",
        ),
    )
    return ui.Card(
        title="Breakdown by Category",
        subtitle="Exact categories from gateway ledger - click any row to filter Ledger & Log",
        content=table,
    )


def build_app_breakdown(summary: dict | None, period: str) -> Any:
    if not isinstance(summary, dict):
        return ui.Card(
            title="Breakdown by Extension & System",
            content=ui.Alert(
                title="Extension breakdown unavailable",
                message="Could not read app breakdown from the gateway.",
                type="warning",
            ),
        )

    items = summary.get("items") or []
    if not items:
        return ui.Card(
            title="Breakdown by Extension & System",
            content=ui.Empty(message="No extension activity recorded in this period", icon="Blocks"),
        )

    total_spent_abs = sum(abs(int(it.get("amount") or 0)) for it in items if int(it.get("amount") or 0) < 0)
    rows: list[dict[str, Any]] = []
    for it in items:
        raw_key = str(it.get("key") or "")
        amt = int(it.get("amount") or 0)
        row_count = int(it.get("rows") or 0)
        share = (
            f"{(abs(amt) / total_spent_abs * 100):.1f}%"
            if amt < 0 and total_spent_abs > 0
            else ("Credit" if amt > 0 else "-")
        )
        rows.append({
            "app": humanize_app(raw_key),
            "rows": f"{row_count:,}",
            "amount": fmt_signed(amt),
            "share": share,
            "filter_app": raw_key if raw_key not in ("", "-") else "",
        })

    table = ui.DataTable(
        columns=[
            ui.DataColumn(key="app", label="Extension / System", width="44%"),
            ui.DataColumn(key="rows", label="Entries", width="16%"),
            ui.DataColumn(key="amount", label="Credits", width="22%"),
            ui.DataColumn(key="share", label="Share", width="18%"),
        ],
        rows=rows,
        on_row_click=ui.Call(
            "__panel__dashboard",
            section="ledger", period=period, view="", entry_id="", cursor="",
        ),
    )
    return ui.Card(
        title="Breakdown by Extension & System",
        subtitle="Click any row to inspect its exact ledger entries",
        content=table,
    )


def build_turn_breakdown(summary: dict | None, period: str) -> Any:
    if not isinstance(summary, dict):
        return None
    items = [it for it in (summary.get("items") or []) if str(it.get("key") or "").strip() not in ("", "-")]
    if not items:
        return None

    rows = [
        {
            "turn": str(it.get("key") or ""),
            "rows": f"{int(it.get('rows') or 0):,}",
            "amount": fmt_signed(it.get("amount")),
            "turn_id": str(it.get("key") or ""),
        }
        for it in items[:15]
    ]
    table = ui.DataTable(
        columns=[
            ui.DataColumn(key="turn", label="Turn ID", width="56%"),
            ui.DataColumn(key="rows", label="Entries", width="18%"),
            ui.DataColumn(key="amount", label="Credits", width="26%"),
        ],
        rows=rows,
        on_row_click=ui.Call(
            "__panel__dashboard",
            section="ledger", period=period, view="", entry_id="", cursor="",
        ),
    )
    return ui.Card(
        title="Top Turns by Cost",
        subtitle="Single-turn totals (model calls + functions + kernel work) - click a turn to inspect every charge",
        content=table,
    )
