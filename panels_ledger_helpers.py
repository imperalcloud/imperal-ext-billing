"""Billing · Ledger formatting, filter chips, and navigation helpers.

Split from panels_ledger.py to keep every module cleanly under 300 lines
and strictly compliant with the worker's R8 DUI parameter contract.
"""
from __future__ import annotations

from typing import Any

from imperal_sdk import ui

LEDGER_PERIODS = [
    ("today", "Today"),
    ("7d", "7 Days"),
    ("30d", "30 Days"),
    ("90d", "90 Days"),
    ("all", "All Time"),
]

QUICK_CATEGORIES = [
    ("", "All"),
    ("model", "AI Models"),
    ("apps", "Extensions"),
    ("kernel_work", "Core Work"),
    ("topups", "Top-Ups"),
    ("plan_credits", "Plan Credits"),
    ("refunds", "Refunds"),
]

OP_OPTIONS = [
    {"value": "", "label": "All Operations"},
    {"value": "charge", "label": "Charges (deduct)"},
    {"value": "credit", "label": "Credits (top-up / grant)"},
    {"value": "refund", "label": "Refunds"},
    {"value": "burn", "label": "Cycle Expiry (burn)"},
    {"value": "clawback", "label": "Clawbacks"},
]

PAGE_SIZE = 50


def fmt_signed(amount: Any) -> str:
    val = int(amount or 0)
    if val > 0:
        return f"+{val:,}"
    if val < 0:
        return f"-{abs(val):,}"
    return "0"


def fmt_usd(val: Any) -> str:
    if val is None:
        return "-"
    num = float(val)
    if num <= 0:
        return "-"
    if num < 0.01:
        return f"${num:.4f}"
    return f"${num:,.2f}"


def short_tokens(n: Any) -> str:
    val = int(n or 0)
    if val >= 1_000_000:
        return f"{val / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if val >= 1_000:
        return f"{val / 1_000:.1f}".rstrip("0").rstrip(".") + "k"
    return str(val)


def humanize_app(app_id: str | None) -> str:
    if not app_id or app_id == "-":
        return "-"
    specials = {
        "__llm__": "Imperal AI",
        "__coding__": "Coding Agent",
        "__system__": "Imperal Core",
        "__mcp__": "MCP Frames",
    }
    if app_id in specials:
        return specials[app_id]
    return app_id.replace("imperal-ext-", "").replace("-", " ").replace("_", " ").title()


def display_model_name(model: Any, *, byollm: bool = False) -> str:
    """Mask platform/system model identifiers as 'Imperal AI'; preserve user BYOLLM models."""
    if byollm:
        raw = str(model or "").strip()
        return raw if raw and raw != "-" else "Custom Model (BYOLLM)"
    return "Imperal AI"


def describe_entry(item: dict[str, Any]) -> str:
    """Plain-language summary of one canonical ledger entry (never leaks system model IDs)."""
    desc = (item.get("description") or "").strip()
    label = (item.get("label") or "").strip()
    category = str(item.get("category") or "").strip().lower()
    is_model_row = category.startswith("model") or category.startswith("refunds/model") or item.get("app_id") == "__llm__"
    app = humanize_app(item.get("app_id"))
    tool = (item.get("tool_name") or "").strip()
    if tool:
        for prefix in ("tool_", "skeleton_", "__panel__"):
            if tool.startswith(prefix):
                tool = tool[len(prefix):]
                break
        tool = tool.replace("_", " ").replace("-", " ").title()

    if is_model_row and not item.get("byollm"):
        if desc and desc.lower() not in (label.lower(), "action", "llm"):
            return desc
        if label:
            return label
        return "Imperal AI"

    if desc and desc.lower() not in (label.lower(), "action", "llm"):
        return desc
    if tool and app != "-":
        return f"{app}: {tool}"
    if label:
        return label
    if app != "-":
        return app
    return (item.get("reason") or item.get("op") or "Ledger entry").replace("_", " ").title()


def nav_call(
    *,
    period: str = "30d",
    filter_category: str = "",
    filter_app: str = "",
    filter_op: str = "",
    turn_id: str = "",
    cursor: str = "",
    view: str = "",
    entry_id: str = "",
) -> Any:
    return ui.Call(
        "__panel__dashboard",
        section="ledger",
        period=period,
        filter_category=filter_category,
        filter_app=filter_app,
        filter_type=filter_op,
        turn_id=turn_id,
        cursor=cursor,
        view=view,
        entry_id=entry_id,
        tab="",
        event_id="",
        app_id="",
        offset=0,
    )


def build_period_bar(period: str, filter_category: str, filter_app: str, filter_op: str, turn_id: str) -> Any:
    return ui.Stack(
        direction="h",
        gap=1,
        wrap=True,
        children=[
            ui.Button(
                label,
                size="sm",
                variant="primary" if period == slug else "ghost",
                on_click=nav_call(
                    period=slug,
                    filter_category=filter_category,
                    filter_app=filter_app,
                    filter_op=filter_op,
                    turn_id=turn_id,
                    cursor="",
                ),
            )
            for slug, label in LEDGER_PERIODS
        ],
    )


def build_quick_category_chips(
    period: str, filter_category: str, filter_app: str, filter_op: str, turn_id: str,
) -> Any:
    cur_root = (filter_category or "").split("/")[0]
    chips = []
    for cat_key, label in QUICK_CATEGORIES:
        active = (filter_category == cat_key) or (bool(cat_key) and cur_root == cat_key)
        chips.append(
            ui.Button(
                label,
                size="sm",
                variant="primary" if active else "secondary",
                on_click=nav_call(
                    period=period,
                    filter_category=cat_key,
                    filter_app=filter_app,
                    filter_op=filter_op,
                    turn_id=turn_id,
                    cursor="",
                ),
            )
        )
    return ui.Stack(direction="h", gap=1, wrap=True, children=chips)
