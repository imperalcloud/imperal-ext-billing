"""Billing · Canonical Ledger & Activity Log (single source of truth via gateway).

Reads strictly from imperal-auth-gateway:
  - GET /v1/billing/ledger             (keyset-paginated journal with filters)
  - GET /v1/billing/ledger/{entry_id}  (full entry drill-down via panels_ledger_detail)
  - GET /v1/billing/ledger/summary     (dynamic filter options & period totals)
  - Tool export_csv                    (canonical /v1/billing/ledger/export.csv)
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from imperal_sdk import ui

from formatters import format_time
import gateway_billing as gw
from panels_ledger_detail import build_ledger_entry_detail  # noqa: F401 - re-export
from panels_ledger_helpers import (
    OP_OPTIONS as _OP_OPTIONS,
    PAGE_SIZE as _PAGE_SIZE,
    build_period_bar as _build_period_bar,
    build_quick_category_chips as _build_quick_category_chips,
    describe_entry as _describe_entry,
    fmt_signed as _fmt_signed,
    humanize_app as _humanize_app,
    nav_call as _nav_call,
)

log = logging.getLogger("ext.billing.panels_ledger")


def _filter_selects(
    active_period: str, filter_category: str, filter_app: str, filter_op: str, turn_id: str,
    cat_options: list[dict[str, str]], app_options: list[dict[str, str]],
) -> Any:
    base = dict(section="ledger", period=active_period, filter_category=filter_category,
                filter_app=filter_app, filter_type=filter_op, turn_id=turn_id, cursor="")
    specs = [
        ("Category", "All Categories", "filter_category", filter_category, cat_options, "filter_category"),
        ("Source / Extension", "All Sources / Apps", "filter_app", filter_app, app_options, "filter_app"),
        ("Operation", "All Operations", "filter_type", filter_op, _OP_OPTIONS, "filter_type"),
    ]
    return ui.Grid(
        columns=3,
        gap=2,
        children=[
            ui.Stack(direction="v", gap=1, children=[
                ui.Text(title, variant="caption"),
                ui.Select(
                    placeholder=placeholder, param_name=param, value=val, options=opts,
                    on_change=ui.Call("__panel__dashboard", **{**base, key: "${value}"}),
                ),
            ])
            for title, placeholder, param, val, opts, key in specs
        ],
    )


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

    page, apps_summary, cats_summary = await asyncio.gather(
        gw.get_ledger(
            ctx,
            start=start,
            end=end,
            category=filter_category or None,
            app_id=filter_app or None,
            op=filter_op or None,
            turn_id=turn_id or None,
            cursor=cursor or None,
            limit=_PAGE_SIZE,
        ),
        gw.get_ledger_summary(ctx, start=start, end=end, group_by="app"),
        gw.get_ledger_summary(ctx, start=start, end=end, group_by="category"),
    )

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
        if key and key not in seen_cats:
            seen_cats.add(key)
            cat_options.append({"value": key, "label": str(it.get("label") or key)})
    if filter_category and filter_category not in seen_cats:
        cat_options.append({"value": filter_category, "label": filter_category})

    page_spent = sum(-int(it.get("amount") or 0) for it in items if int(it.get("amount") or 0) < 0)
    page_added = sum(int(it.get("amount") or 0) for it in items if int(it.get("amount") or 0) > 0)
    net_page = page_added - page_spent

    children: list[Any] = []
    if turn_id:
        children.append(ui.Alert(
            title=f"Filtered by Turn: {turn_id}",
            message="Showing every ledger charge and refund recorded for this single turn.",
            type="info",
        ))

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
        action_row_items.append(ui.Button(
            "Reset filters",
            icon="RotateCcw",
            size="sm",
            variant="ghost",
            on_click=_nav_call(period=active_period),
        ))

    children.append(ui.Card(
        title="Credit Ledger & Activity Log",
        subtitle=f"Canonical gateway journal ({tz_name}) - click any row for full call & refund breakdown",
        content=ui.Stack(direction="v", gap=2, children=[
            *header_controls,
            _filter_selects(active_period, filter_category, filter_app, filter_op, turn_id, cat_options, app_options),
            ui.Stack(direction="h", gap=1, wrap=True, children=action_row_items),
        ]),
    ))

    children.append(ui.Stats(columns=4, children=[
        ui.Stat(
            label="Entries Shown",
            value=str(len(items)),
            icon="List",
            color="blue",
            trend="Keyset page" if cursor else "Newest entries",
        ),
        ui.Stat(label="Debits (Page)", value=f"-{page_spent:,}" if page_spent else "0", icon="ArrowDownRight", color="red"),
        ui.Stat(label="Credits (Page)", value=f"+{page_added:,}" if page_added else "0", icon="ArrowUpRight", color="green"),
        ui.Stat(label="Net Change", value=_fmt_signed(net_page), icon="Scale", color="green" if net_page >= 0 else "yellow"),
    ]))

    rows = [
        {
            "entry_id": str(it.get("id") or ""),
            "event_id": str(it.get("event_id") or ""),
            "when": format_time(str(it.get("at") or ""), tz_name),
            "category": str(it.get("label") or it.get("category") or "-"),
            "summary": _describe_entry(it),
            "op": str(it.get("op") or it.get("kind") or "-"),
            "credits": _fmt_signed(it.get("amount")),
        }
        for it in items
    ]

    table_body: Any = (
        ui.DataTable(
            columns=[
                ui.DataColumn(key="when", label="When", width="17%"),
                ui.DataColumn(key="category", label="Category", width="22%"),
                ui.DataColumn(key="summary", label="What Happened", width="35%"),
                ui.DataColumn(key="op", label="Op", width="11%"),
                ui.DataColumn(key="credits", label="Credits", width="15%"),
            ],
            rows=rows,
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
        if rows
        else ui.Empty(message="No ledger entries match the current filters.", icon="List")
    )

    pagination_btns = []
    if cursor:
        pagination_btns.append(ui.Button(
            "Back to Newest", icon="ChevronsLeft", size="sm", variant="secondary",
            on_click=_nav_call(
                period=active_period, filter_category=filter_category,
                filter_app=filter_app, filter_op=filter_op, turn_id=turn_id, cursor="",
            ),
        ))
    if next_cursor:
        pagination_btns.append(ui.Button(
            "Load Older Entries", icon="ChevronRight", size="sm", variant="primary",
            on_click=_nav_call(
                period=active_period, filter_category=filter_category,
                filter_app=filter_app, filter_op=filter_op, turn_id=turn_id, cursor=str(next_cursor),
            ),
        ))

    table_children: list[Any] = [table_body]
    if pagination_btns:
        table_children.append(ui.Stack(direction="h", gap=2, children=pagination_btns))
    else:
        table_children.append(ui.Text(
            f"Showing {len(rows)} ledger entries ({tz_name}) - end of matching history.",
            variant="caption",
        ))

    children.append(ui.Card(content=ui.Stack(direction="v", gap=2, children=table_children)))
    return ui.Stack(direction="v", gap=3, children=children, className="p-3 max-w-5xl mx-auto")
