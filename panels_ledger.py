"""Billing · Canonical Ledger & Activity Log (single source of truth via gateway).

Reads strictly from imperal-auth-gateway:
  - GET /v1/billing/ledger             (keyset-paginated journal with category, app, op, turn filters)
  - GET /v1/billing/ledger/{entry_id}  (full entry drill-down: parent, refunds, llm_call_usage, earnings)
  - GET /v1/billing/ledger/summary     (dynamic filter options & period totals)
  - Tool export_csv                    (canonical /v1/billing/ledger/export.csv)

Zero direct SQL queries, zero fabricated balances.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from imperal_sdk import ui

from formatters import format_time, format_time_full
import gateway_billing as gw

log = logging.getLogger("ext.billing.panels_ledger")

_LEDGER_PERIODS = [
    ("today", "Today"),
    ("7d", "7 Days"),
    ("30d", "30 Days"),
    ("90d", "90 Days"),
    ("all", "All Time"),
]

_QUICK_CATEGORIES = [
    ("", "All"),
    ("model", "AI Models"),
    ("apps", "Extensions"),
    ("kernel_work", "Core Work"),
    ("topups", "Top-Ups"),
    ("plan_credits", "Plan Credits"),
    ("refunds", "Refunds"),
]

_OP_OPTIONS = [
    {"value": "", "label": "All Operations"},
    {"value": "charge", "label": "Charges (deduct)"},
    {"value": "credit", "label": "Credits (top-up / grant)"},
    {"value": "refund", "label": "Refunds"},
    {"value": "burn", "label": "Cycle Expiry (burn)"},
    {"value": "clawback", "label": "Clawbacks"},
]

_PAGE_SIZE = 50


def _fmt_signed(amount: Any) -> str:
    val = int(amount or 0)
    if val > 0:
        return f"+{val:,}"
    if val < 0:
        return f"-{abs(val):,}"
    return "0"


def _fmt_usd(val: Any) -> str:
    if val is None:
        return "-"
    num = float(val)
    if num <= 0:
        return "-"
    if num < 0.01:
        return f"${num:.4f}"
    return f"${num:,.2f}"


def _short_tokens(n: Any) -> str:
    val = int(n or 0)
    if val >= 1_000_000:
        return f"{val / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if val >= 1_000:
        return f"{val / 1_000:.1f}".rstrip("0").rstrip(".") + "k"
    return str(val)


def _humanize_app(app_id: str | None) -> str:
    if not app_id or app_id == "-":
        return "-"
    specials = {
        "__llm__": "AI Models",
        "__coding__": "Coding Agent",
        "__system__": "Imperal Core",
        "__mcp__": "MCP Frames",
    }
    if app_id in specials:
        return specials[app_id]
    return app_id.replace("imperal-ext-", "").replace("-", " ").replace("_", " ").title()


def _describe_entry(item: dict[str, Any]) -> str:
    """Plain-language summary of one canonical ledger entry."""
    desc = (item.get("description") or "").strip()
    label = (item.get("label") or "").strip()
    app = _humanize_app(item.get("app_id"))
    tool = (item.get("tool_name") or "").strip()
    if tool:
        for prefix in ("tool_", "skeleton_", "__panel__"):
            if tool.startswith(prefix):
                tool = tool[len(prefix):]
                break
        tool = tool.replace("_", " ").replace("-", " ").title()

    if desc and desc.lower() not in (label.lower(), "action", "llm"):
        return desc
    if tool and app != "-":
        return f"{app}: {tool}"
    if label:
        return label
    if app != "-":
        return app
    return (item.get("reason") or item.get("op") or "Ledger entry").replace("_", " ").title()


def _nav_call(
    *,
    period: str = "30d",
    filter_category: str = "",
    filter_app: str = "",
    filter_op: str = "",
    turn_id: str = "",
    cursor: str = "",
    view: str = "",
    entry_id: str = "",
):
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


def _build_period_bar(period: str, filter_category: str, filter_app: str, filter_op: str, turn_id: str):
    return ui.Stack(
        direction="h",
        gap=1,
        wrap=True,
        children=[
            ui.Button(
                label,
                size="sm",
                variant="primary" if period == slug else "ghost",
                on_click=_nav_call(
                    period=slug,
                    filter_category=filter_category,
                    filter_app=filter_app,
                    filter_op=filter_op,
                    turn_id=turn_id,
                    cursor="",
                ),
            )
            for slug, label in _LEDGER_PERIODS
        ],
    )


def _build_quick_category_chips(
    period: str, filter_category: str, filter_app: str, filter_op: str, turn_id: str
):
    cur_root = (filter_category or "").split("/")[0]
    chips = []
    for cat_key, label in _QUICK_CATEGORIES:
        active = (filter_category == cat_key) or (cat_key and cur_root == cat_key)
        chips.append(
            ui.Button(
                label,
                size="sm",
                variant="primary" if active else "secondary",
                on_click=_nav_call(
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


async def build_ledger_section(
    ctx,
    *,
    period: str = "30d",
    filter_category: str = "",
    filter_app: str = "",
    filter_op: str = "",
    turn_id: str = "",
    cursor: str = "",
) -> Any:
    """Canonical Ledger & Activity Log view with filters, cursor pagination, and CSV export."""
    active_period = period if period in gw.PERIOD_SPANS else "30d"
    start, end = gw.period_to_date_range(active_period)

    page_coro = gw.get_ledger(
        ctx,
        start=start,
        end=end,
        category=filter_category or None,
        app_id=filter_app or None,
        op=filter_op or None,
        turn_id=turn_id or None,
        cursor=cursor or None,
        limit=_PAGE_SIZE,
    )
    apps_coro = gw.get_ledger_summary(ctx, start=start, end=end, group_by="app")
    cats_coro = gw.get_ledger_summary(ctx, start=start, end=end, group_by="category")

    page, apps_summary, cats_summary = await asyncio.gather(page_coro, apps_coro, cats_coro)

    header_controls = [
        _build_period_bar(active_period, filter_category, filter_app, filter_op, turn_id),
        _build_quick_category_chips(active_period, filter_category, filter_app, filter_op, turn_id),
    ]

    if page is None:
        return ui.Stack(
            direction="v",
            gap=3,
            children=header_controls + [
                ui.Alert(
                    title="Ledger temporarily unavailable",
                    message=(
                        "Could not read the canonical ledger from the billing gateway. "
                        "No fallback or estimated rows are shown."
                    ),
                    type="warning",
                )
            ],
            className="p-3 max-w-5xl mx-auto",
        )

    tz_name = str(page.get("timezone") or "UTC")
    items = page.get("items") or []
    next_cursor = page.get("next_cursor")

    # Dynamic filter dropdown options from the same gateway summary
    app_options = [{"value": "", "label": "All Sources / Apps"}]
    seen_apps = {""}
    for it in (apps_summary or {}).get("items") or []:
        key = str(it.get("key") or "")
        if key and key not in seen_apps:
            seen_apps.add(key)
            app_options.append({"value": key, "label": _humanize_app(key)})
    if filter_app and filter_app not in seen_apps:
        app_options.append({"value": filter_app, "label": _humanize_app(filter_app)})

    cat_options = [{"value": "", "label": "All Categories"}]
    seen_cats = {""}
    for it in (cats_summary or {}).get("items") or []:
        key = str(it.get("key") or "")
        lbl = str(it.get("label") or key)
        if key and key not in seen_cats:
            seen_cats.add(key)
            cat_options.append({"value": key, "label": lbl})
    if filter_category and filter_category not in seen_cats:
        cat_options.append({"value": filter_category, "label": filter_category})

    # Compute page-level summary metrics from the actual returned rows
    page_spent = sum(-int(it.get("amount") or 0) for it in items if int(it.get("amount") or 0) < 0)
    page_added = sum(int(it.get("amount") or 0) for it in items if int(it.get("amount") or 0) > 0)
    net_page = page_added - page_spent

    children: list[Any] = []

    # Active filter banner (turn drill-down or custom category/app filter)
    if turn_id:
        children.append(
            ui.Alert(
                title=f"Filtered by Turn: {turn_id}",
                message="Showing every ledger charge and refund recorded for this single turn.",
                type="info",
            )
        )

    # Filter bar Card
    filter_selects = ui.Grid(
        columns=3,
        gap=2,
        children=[
            ui.Select(
                label="Category",
                param_name="filter_category",
                value=filter_category,
                options=cat_options,
                on_change=ui.Call(
                    "__panel__dashboard",
                    section="ledger",
                    period=active_period,
                    filter_category="${value}",
                    filter_app=filter_app,
                    filter_type=filter_op,
                    turn_id=turn_id,
                    cursor="",
                ),
            ),
            ui.Select(
                label="Source / Extension",
                param_name="filter_app",
                value=filter_app,
                options=app_options,
                on_change=ui.Call(
                    "__panel__dashboard",
                    section="ledger",
                    period=active_period,
                    filter_category=filter_category,
                    filter_app="${value}",
                    filter_type=filter_op,
                    turn_id=turn_id,
                    cursor="",
                ),
            ),
            ui.Select(
                label="Operation",
                param_name="filter_type",
                value=filter_op,
                options=_OP_OPTIONS,
                on_change=ui.Call(
                    "__panel__dashboard",
                    section="ledger",
                    period=active_period,
                    filter_category=filter_category,
                    filter_app=filter_app,
                    filter_type="${value}",
                    turn_id=turn_id,
                    cursor="",
                ),
            ),
        ],
    )

    action_row_items = [
        ui.Button(
            "Export CSV",
            icon="Download",
            size="sm",
            variant="secondary",
            on_click=ui.Call(
                "export_csv",
                period=active_period,
                category=filter_category,
                app_id=filter_app,
                tx_type=filter_op,
            ),
        ),
    ]
    if filter_category or filter_app or filter_op or turn_id or cursor:
        action_row_items.append(
            ui.Button(
                "Reset filters",
                icon="RotateCcw",
                size="sm",
                variant="ghost",
                on_click=_nav_call(period=active_period),
            )
        )

    children.append(
        ui.Card(
            title="Credit Ledger & Activity Log",
            subtitle=f"Canonical gateway journal ({tz_name}) - click any row for full call & refund breakdown",
            content=ui.Stack(
                direction="v",
                gap=2,
                children=[
                    *header_controls,
                    filter_selects,
                    ui.Stack(direction="h", gap=1, wrap=True, children=action_row_items),
                ],
            ),
        )
    )

    children.append(
        ui.Stats(
            columns=4,
            children=[
                ui.Stat(
                    label="Entries Shown",
                    value=str(len(items)),
                    icon="List",
                    color="blue",
                    description="Keyset page" if cursor else "Newest entries",
                ),
                ui.Stat(
                    label="Debits (Page)",
                    value=f"-{page_spent:,}" if page_spent else "0",
                    icon="ArrowDownRight",
                    color="red",
                ),
                ui.Stat(
                    label="Credits (Page)",
                    value=f"+{page_added:,}" if page_added else "0",
                    icon="ArrowUpRight",
                    color="green",
                ),
                ui.Stat(
                    label="Net Change",
                    value=_fmt_signed(net_page),
                    icon="Scale",
                    color="green" if net_page >= 0 else "yellow",
                ),
            ],
        )
    )

    rows = []
    for it in items:
        rows.append(
            {
                "entry_id": str(it.get("id") or ""),
                "event_id": str(it.get("event_id") or ""),
                "when": format_time(str(it.get("at") or ""), tz_name),
                "category": str(it.get("label") or it.get("category") or "-"),
                "summary": _describe_entry(it),
                "op": str(it.get("op") or it.get("kind") or "-"),
                "credits": _fmt_signed(it.get("amount")),
            }
        )

    table = ui.DataTable(
        columns=[
            ui.DataColumn(key="when", label="When", width="17%"),
            ui.DataColumn(key="category", label="Category", width="22%"),
            ui.DataColumn(key="summary", label="What Happened", width="35%"),
            ui.DataColumn(key="op", label="Op", width="11%"),
            ui.DataColumn(key="credits", label="Credits", width="15%"),
        ],
        rows=rows,
        sticky_header=True,
        empty_text="No ledger entries match the current filters.",
        on_row_click=ui.Call(
            "__panel__dashboard",
            section="ledger",
            view="ledger_entry",
            period=active_period,
            filter_category=filter_category,
            filter_app=filter_app,
            filter_type=filter_op,
            turn_id=turn_id,
            cursor=cursor,
        ),
    )

    pagination_btns = []
    if cursor:
        pagination_btns.append(
            ui.Button(
                "Back to Newest",
                icon="ChevronsLeft",
                size="sm",
                variant="secondary",
                on_click=_nav_call(
                    period=active_period,
                    filter_category=filter_category,
                    filter_app=filter_app,
                    filter_op=filter_op,
                    turn_id=turn_id,
                    cursor="",
                ),
            )
        )
    if next_cursor:
        pagination_btns.append(
            ui.Button(
                "Load Older Entries",
                icon="ChevronRight",
                size="sm",
                variant="primary",
                on_click=_nav_call(
                    period=active_period,
                    filter_category=filter_category,
                    filter_app=filter_app,
                    filter_op=filter_op,
                    turn_id=turn_id,
                    cursor=str(next_cursor),
                ),
            )
        )

    table_children: list[Any] = [table]
    if pagination_btns:
        table_children.append(ui.Stack(direction="h", gap=2, children=pagination_btns))
    else:
        table_children.append(
            ui.Text(
                f"Showing {len(rows)} ledger entries ({tz_name}) - end of matching history.",
                variant="caption",
            )
        )

    children.append(ui.Card(content=ui.Stack(direction="v", gap=2, children=table_children)))

    return ui.Stack(
        direction="v",
        gap=3,
        children=children,
        className="p-3 max-w-5xl mx-auto",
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
        on_click=_nav_call(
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
                on_click=_nav_call(period=period, turn_id=entry_turn),
            )
        )

    kv_items = [
        {"key": "Entry ID", "value": f"#{detail.get('id')}"},
        {"key": "Event ID", "value": str(detail.get("event_id") or "-")},
        {"key": "Timestamp", "value": format_time_full(str(detail.get("at") or ""), tz)},
        {"key": "Category", "value": f"{detail.get('label') or '-'} ({detail.get('category') or '-'})"},
        {"key": "Operation", "value": str(detail.get("op") or detail.get("kind") or "-")},
        {"key": "Source / App", "value": _humanize_app(detail.get("app_id"))},
    ]
    if detail.get("tool_name"):
        kv_items.append({"key": "Tool / Function", "value": str(detail["tool_name"])})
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
        subtitle=_describe_entry(detail),
        content=ui.Stack(
            direction="v",
            gap=2,
            children=[
                ui.Stack(
                    direction="h",
                    gap=1,
                    wrap=True,
                    children=[
                        ui.Badge(f"{_fmt_signed(amount)} credits", color=amount_color),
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

    # Parent charge (if this row is a refund or clawback)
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
                            f"({_fmt_signed(parent.get('amount'))} credits)",
                            variant="body",
                        ),
                        ui.Button(
                            "Inspect Original",
                            icon="ExternalLink",
                            size="sm",
                            variant="secondary",
                            on_click=_nav_call(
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

    # Linked refunds (if this charge was refunded)
    refunds = detail.get("refunds") or []
    if refunds:
        refund_rows = [
            {
                "entry_id": str(r.get("id") or ""),
                "when": format_time_full(str(r.get("at") or ""), tz),
                "op": str(r.get("op") or "refund"),
                "reason": str(r.get("description") or r.get("reason") or "Refund"),
                "credits": _fmt_signed(r.get("amount")),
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

    # Recorded LLM calls linked to this ledger batch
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
                    "model": str(c.get("model") or "-"),
                    "purpose": purpose,
                    "in": _short_tokens(c.get("fresh_in")),
                    "cache": _short_tokens(c.get("cache_read")),
                    "write": _short_tokens(write_tok),
                    "out": _short_tokens(c.get("out")),
                    "usd": _fmt_usd(c.get("cost_usd")),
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

    return ui.Stack(
        direction="v",
        gap=3,
        children=children,
        className="p-3 max-w-5xl mx-auto",
    )
