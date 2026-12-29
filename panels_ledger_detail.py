"""Billing · Ledger entry drill-down audit view (GET /v1/billing/ledger/{entry_id}).

Split from panels_ledger.py to stay cleanly under 300 lines and 100% compliant
with the worker's R8 DUI parameter contract.
"""
from __future__ import annotations

from typing import Any

from imperal_sdk import ui

from formatters import format_time_full
import gateway_billing as gw
from panels_ledger_helpers import (
    describe_entry,
    display_model_name,
    fmt_signed,
    fmt_usd,
    humanize_app,
    nav_call,
    short_tokens,
)


async def build_ledger_entry_detail(
    ctx,
    entry_id: str | int,
    *,
    period: str = "30d",
    filter_category: str = "",
    filter_app: str = "",
    filter_op: str = "",
    turn_id: str = "",
    cursor: str = "",
    tz: str = "UTC",
) -> Any:
    """Detailed audit view for one canonical ledger entry from GET /v1/billing/ledger/{entry_id}."""
    back_btn = ui.Button(
        "Back to Ledger",
        icon="ArrowLeft",
        size="sm",
        variant="ghost",
        on_click=nav_call(
            period=period,
            filter_category=filter_category,
            filter_app=filter_app,
            filter_op=filter_op,
            turn_id=turn_id,
            cursor=cursor,
        ),
    )

    try:
        eid = int(str(entry_id).strip())
    except (ValueError, TypeError):
        return ui.Stack(
            direction="v",
            gap=2,
            children=[
                back_btn,
                ui.Alert(title="Invalid Entry ID", message=f"Cannot inspect ledger entry '{entry_id}'.", type="warning"),
            ],
            className="p-3 max-w-5xl mx-auto",
        )

    detail = await gw.get_ledger_entry(ctx, eid)
    if detail is None:
        return ui.Stack(
            direction="v",
            gap=2,
            children=[
                back_btn,
                ui.Alert(
                    title="Entry Not Found",
                    message=f"Ledger entry #{eid} was not found or could not be loaded from the gateway.",
                    type="warning",
                ),
            ],
            className="p-3 max-w-5xl mx-auto",
        )

    amount = int(detail.get("amount") or 0)
    amount_color = "green" if amount > 0 else ("red" if amount < 0 else "gray")
    entry_turn = str(detail.get("turn_id") or "")

    top_actions = [back_btn]
    if entry_turn:
        top_actions.append(
            ui.Button(
                "View Full Turn in Ledger",
                icon="GitBranch",
                size="sm",
                variant="secondary",
                on_click=nav_call(period=period, turn_id=entry_turn),
            )
        )

    kv_items = [
        {"key": "Entry ID", "value": f"#{detail.get('id')}"},
        {"key": "Event ID", "value": str(detail.get("event_id") or "-")},
        {"key": "Timestamp", "value": format_time_full(str(detail.get("at") or ""), tz)},
        {"key": "Category", "value": f"{detail.get('label') or '-'} ({detail.get('category') or '-'})"},
        {"key": "Operation", "value": str(detail.get("op") or detail.get("kind") or "-")},
        {"key": "Source / App", "value": humanize_app(detail.get("app_id"))},
    ]
    if detail.get("tool_name"):
        cat_low = str(detail.get("category") or "").strip().lower()
        is_sys_model = (cat_low.startswith("model") or detail.get("app_id") == "__llm__") and not detail.get("byollm")
        tool_val = "Imperal AI" if is_sys_model else str(detail["tool_name"])
        kv_items.append({"key": "Tool / Function", "value": tool_val})
    if detail.get("action_type"):
        kv_items.append({"key": "Action Type", "value": str(detail["action_type"])})
    if entry_turn:
        kv_items.append({"key": "Turn ID", "value": entry_turn})
    if detail.get("description"):
        kv_items.append({"key": "Description", "value": str(detail["description"])})
    if detail.get("refunded"):
        kv_items.append({"key": "Total Refunded", "value": f"+{int(detail['refunded']):,} credits"})

    summary_card = ui.Card(
        title=f"Ledger Entry #{detail.get('id')}",
        subtitle=describe_entry(detail),
        content=ui.Stack(
            direction="v",
            gap=2,
            children=[
                ui.Stack(
                    direction="h",
                    gap=1,
                    wrap=True,
                    children=[
                        ui.Badge(f"{fmt_signed(amount)} credits", color=amount_color),
                        ui.Badge(str(detail.get("label") or detail.get("category") or "Entry"), color="blue"),
                        ui.Badge(str(detail.get("op") or detail.get("kind") or "entry"), color="gray"),
                    ],
                ),
                ui.KeyValue(items=kv_items, columns=2),
            ],
        ),
    )

    children: list[Any] = [
        ui.Stack(direction="h", gap=2, wrap=True, children=top_actions),
        summary_card,
    ]

    parent = detail.get("parent")
    if isinstance(parent, dict) and parent.get("id"):
        children.append(
            ui.Card(
                title="Original Charge",
                subtitle="The charge entry this refund/clawback reverses",
                content=ui.Stack(
                    direction="h",
                    gap=2,
                    children=[
                        ui.Text(
                            f"Entry #{parent['id']} - {parent.get('label') or parent.get('category')} "
                            f"({fmt_signed(parent.get('amount'))} credits)",
                            variant="body",
                        ),
                        ui.Button(
                            "Inspect Original",
                            icon="ExternalLink",
                            size="sm",
                            variant="secondary",
                            on_click=nav_call(
                                period=period,
                                filter_category=filter_category,
                                filter_app=filter_app,
                                filter_op=filter_op,
                                turn_id=turn_id,
                                cursor=cursor,
                                view="ledger_entry",
                                entry_id=str(parent["id"]),
                            ),
                        ),
                    ],
                ),
            )
        )

    refunds = detail.get("refunds") or []
    if refunds:
        refund_rows = [
            {
                "entry_id": str(r.get("id") or ""),
                "when": format_time_full(str(r.get("at") or ""), tz),
                "op": str(r.get("op") or "refund"),
                "reason": str(r.get("description") or r.get("reason") or "Refund"),
                "credits": fmt_signed(r.get("amount")),
            }
            for r in refunds
        ]
        children.append(
            ui.Card(
                title="Linked Refunds",
                subtitle=f"{len(refund_rows)} refund(s) totaling +{int(detail.get('refunded') or 0):,} credits",
                content=ui.DataTable(
                    columns=[
                        ui.DataColumn(key="when", label="When", width="26%"),
                        ui.DataColumn(key="op", label="Op", width="14%"),
                        ui.DataColumn(key="reason", label="Reason", width="40%"),
                        ui.DataColumn(key="credits", label="Credits", width="20%"),
                    ],
                    rows=refund_rows,
                    on_row_click=ui.Call(
                        "__panel__dashboard",
                        section="ledger",
                        view="ledger_entry",
                        period=period,
                        filter_category=filter_category,
                        filter_app=filter_app,
                        filter_type=filter_op,
                        turn_id=turn_id,
                        cursor=cursor,
                    ),
                ),
            )
        )

    calls = detail.get("calls") or []
    if calls:
        call_rows = []
        for c in calls:
            write_tok = int(c.get("cache_write_5m") or 0) + int(c.get("cache_write_1h") or 0)
            purpose = str(c.get("purpose") or "work")
            if c.get("kind") == "service":
                purpose = f"{purpose} (service)"
            if c.get("byollm"):
                purpose = f"{purpose} [BYOLLM]"
            call_rows.append(
                {
                    "model": display_model_name(c.get("model"), byollm=bool(c.get("byollm"))),
                    "purpose": purpose,
                    "in": short_tokens(c.get("fresh_in")),
                    "cache": short_tokens(c.get("cache_read")),
                    "write": short_tokens(write_tok),
                    "out": short_tokens(c.get("out")),
                    "usd": fmt_usd(c.get("cost_usd")),
                    "credits": f"{int(c.get('credits') or 0):,}",
                }
            )
        children.append(
            ui.Card(
                title="Recorded Model Calls in This Charge",
                subtitle=f"{len(call_rows)} exact LLM call(s) settled by this ledger batch",
                content=ui.DataTable(
                    columns=[
                        ui.DataColumn(key="model", label="Model", width="24%"),
                        ui.DataColumn(key="purpose", label="Task / Kind", width="20%"),
                        ui.DataColumn(key="in", label="In", width="9%"),
                        ui.DataColumn(key="cache", label="Cache", width="9%"),
                        ui.DataColumn(key="write", label="Write", width="9%"),
                        ui.DataColumn(key="out", label="Out", width="9%"),
                        ui.DataColumn(key="usd", label="USD", width="10%"),
                        ui.DataColumn(key="credits", label="Credits", width="10%"),
                    ],
                    rows=call_rows,
                ),
            )
        )

    return ui.Stack(direction="v", gap=3, children=children, className="p-3 max-w-5xl mx-auto")
