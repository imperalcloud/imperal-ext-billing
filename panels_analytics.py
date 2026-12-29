"""Billing · Unified Analytics & Breakdown (single source of truth via gateway).

Every number comes strictly from imperal-auth-gateway:
  - /v1/billing/spend                  (local-TZ totals + daily spend series)
  - /v1/billing/ledger/summary         (category, app, day, and turn breakdowns)
  - /v1/internal/billing/llm-usage     (recorded model calls, K.3 spec)
  - /v1/billing/pricing-schema + Redis (canonical platform & extension pricing)
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from imperal_sdk import ui

from app import _user_id, get_pricing_config
import gateway_billing as gw
from panels_analytics_tables import (
    build_app_breakdown as _build_app_breakdown,
    build_category_breakdown as _build_category_breakdown,
    build_turn_breakdown as _build_turn_breakdown,
    fmt_credits as _fmt_credits,
)
from panels_tabs_llm import _build_llm_costs

log = logging.getLogger("ext.billing.panels_analytics")

_ANALYTICS_PERIODS = [
    ("today", "Today"),
    ("7d", "7 Days"),
    ("30d", "30 Days"),
    ("90d", "90 Days"),
    ("all", "All Time"),
]

_ANALYTICS_TABS = [
    ("overview", "Breakdown & Trends", "PieChart"),
    ("llm_costs", "LLM Costs", "Cpu"),
    ("pricing", "Pricing Schema", "Tag"),
]


def _analytics_period_bar(current: str, tab: str, cut: str = "") -> Any:
    buttons = [
        ui.Button(
            label,
            size="sm",
            variant="primary" if current == slug else "ghost",
            on_click=ui.Call(
                "__panel__dashboard",
                section="analytics", tab=tab, period=slug, filter_type=cut,
                view="", event_id="", app_id="", entry_id="", cursor="",
            ),
        )
        for slug, label in _ANALYTICS_PERIODS
    ]
    return ui.Stack(direction="h", gap=1, wrap=True, children=buttons)


def _analytics_subtab_bar(current_tab: str, period: str) -> Any:
    buttons = [
        ui.Button(
            label,
            icon=icon,
            size="sm",
            variant="primary" if current_tab == tid else "ghost",
            on_click=ui.Call(
                "__panel__dashboard",
                section="analytics", tab=tid, period=period,
                view="", event_id="", app_id="", entry_id="",
                filter_app="", filter_type="", filter_category="", cursor="",
            ),
        )
        for tid, label, icon in _ANALYTICS_TABS
    ]
    return ui.Stack(direction="h", gap=1, wrap=True, children=buttons, sticky=True)


async def _build_analytics_overview(ctx, period: str) -> Any:
    start, end = gw.period_to_date_range(period)

    spend_data, cat_summary, app_summary, turn_summary = await asyncio.gather(
        gw.get_spend(ctx, start=start, end=end),
        gw.get_ledger_summary(ctx, start=start, end=end, group_by="category"),
        gw.get_ledger_summary(ctx, start=start, end=end, group_by="app"),
        gw.get_ledger_summary(ctx, start=start, end=end, group_by="turn"),
    )

    children: list[Any] = [
        ui.Stack(
            direction="h", gap=2, wrap=True, justify="between", align="center",
            children=[
                _analytics_period_bar(period, "overview"),
                ui.Button(
                    "Open Full Ledger",
                    icon="ScrollText",
                    variant="secondary",
                    size="sm",
                    on_click=ui.Call(
                        "__panel__dashboard",
                        section="ledger", period=period, view="", entry_id="", cursor="",
                    ),
                ),
            ],
        )
    ]

    if spend_data is None and cat_summary is None:
        children.append(
            ui.Alert(
                title="Analytics temporarily unavailable",
                message=(
                    "Could not reach the billing gateway (/v1/billing/spend and /v1/billing/ledger/summary). "
                    "No guessed numbers are displayed."
                ),
                type="warning",
            )
        )
        return ui.Stack(direction="v", gap=3, children=children)

    totals = (spend_data or {}).get("totals") or {}
    tz_name = str((spend_data or {}).get("timezone") or (cat_summary or {}).get("timezone") or "UTC")

    cat_items = (cat_summary or {}).get("items") or []
    period_spent = sum(abs(int(it.get("amount") or 0)) for it in cat_items if int(it.get("amount") or 0) < 0)
    period_credits_in = sum(int(it.get("amount") or 0) for it in cat_items if int(it.get("amount") or 0) > 0)
    period_rows = int(((cat_summary or {}).get("total") or {}).get("rows") or 0)

    stat_cards = [
        ui.Stat(
            label="Spent (Selected Period)",
            value=f"-{_fmt_credits(period_spent)}",
            trend=f"{period_rows:,} ledger entries",
            icon="TrendingDown",
            color="red" if period_spent > 0 else "gray",
        ),
        ui.Stat(
            label="Credits Added (Period)",
            value=f"+{_fmt_credits(period_credits_in)}",
            trend="Top-ups, plan credits & refunds",
            icon="TrendingUp",
            color="green" if period_credits_in > 0 else "gray",
        ),
        ui.Stat(
            label="Spent Today",
            value=f"-{_fmt_credits(totals.get('today', 0))}",
            trend=f"Local day ({tz_name})",
            icon="Clock",
            color="blue",
        ),
        ui.Stat(
            label="This Calendar Month",
            value=f"-{_fmt_credits(totals.get('month', 0))}",
            trend=f"All time: -{_fmt_credits(totals.get('all', 0))}",
            icon="Calendar",
            color="purple",
        ),
    ]
    children.append(ui.Stats(columns=4, children=stat_cards))

    series = (spend_data or {}).get("series") or []
    if series:
        chart_rows = [
            {
                "day": str(pt.get("day", ""))[5:] if len(str(pt.get("day", ""))) >= 10 else str(pt.get("day", "")),
                "credits": int(pt.get("credits") or 0),
            }
            for pt in series
        ]
        children.append(
            ui.Card(
                title="Daily Credit Spend",
                subtitle=f"Local calendar days in {tz_name} · Source: gateway /v1/billing/spend",
                content=ui.Chart(
                    data=chart_rows,
                    type="bar" if len(chart_rows) <= 35 else "line",
                    x_key="day",
                    height=240,
                ),
            )
        )

    children.append(_build_category_breakdown(cat_summary, period))

    lower_cards = [_build_app_breakdown(app_summary, period)]
    turn_card = _build_turn_breakdown(turn_summary, period)
    if turn_card is not None:
        lower_cards.append(turn_card)

    if len(lower_cards) == 2:
        children.append(ui.Grid(columns=2, gap=3, children=lower_cards))
    else:
        children.extend(lower_cards)

    return ui.Stack(direction="v", gap=3, children=children)


async def _build_pricing_schema_view(ctx) -> Any:
    schema, ext_pricing = await asyncio.gather(
        gw.get_pricing_schema(ctx),
        get_pricing_config(),
    )

    children: list[Any] = []
    if isinstance(schema, dict):
        kv_items = []
        if "token_rate" in schema:
            kv_items.append({"key": "Credit rate", "value": f"{int(schema['token_rate']):,} credits per $1 USD"})
        if "markup" in schema:
            kv_items.append({"key": "Model markup", "value": f"{schema['markup']}x provider cost"})
        if "byollm_share" in schema:
            kv_items.append({"key": "BYOLLM platform share", "value": f"{float(schema['byollm_share']) * 100:.1f}%"})
        if "turn_min" in schema:
            kv_items.append({"key": "Minimum turn charge", "value": f"{int(schema['turn_min']):,} credits"})
        kernel_work = schema.get("kernel_work")
        if isinstance(kernel_work, dict):
            for k, v in sorted(kernel_work.items()):
                kv_items.append({"key": f"Kernel work ({k.replace('_', ' ')})", "value": f"{v} credits"})
        if kv_items:
            children.append(
                ui.Card(
                    title="Platform Pricing Parameters",
                    subtitle="Live from gateway /v1/billing/pricing-schema (unified_config single source of truth)",
                    content=ui.KeyValue(items=kv_items, columns=2),
                )
            )

    ext_rows = (ext_pricing or {}).get("extensions") or []
    ext_content = (
        ui.DataTable(
            columns=[
                ui.DataColumn(key="name", label="Extension", width="36%"),
                ui.DataColumn(key="mode", label="Mode", width="20%"),
                ui.DataColumn(key="fn_count", label="Functions", width="18%"),
                ui.DataColumn(key="price_range", label="Base price (cr)", width="26%"),
            ],
            rows=ext_rows,
        )
        if ext_rows
        else ui.Empty(message="No extension pricing entries found.", icon="Tag")
    )
    children.append(
        ui.Card(
            title="Extension Function Pricing",
            subtitle="Author-defined per-function base prices (no hidden platform fee on direct UI clicks)",
            content=ext_content,
        )
    )

    children.append(
        ui.Alert(
            title="Transparent Turn Pricing",
            message=(
                "Every billed turn equals recorded model calls + author function prices + user-triggered kernel work. "
                "Direct UI clicks by registered users are free."
            ),
            type="info",
        )
    )
    return ui.Stack(direction="v", gap=3, children=children)


async def build_analytics_section(
    ctx,
    *,
    tab: str = "overview",
    period: str = "30d",
    cut: str = "day",
) -> Any:
    """Top-level Analytics & Breakdown center view."""
    uid = _user_id(ctx)
    active_tab = tab if tab in ("overview", "llm_costs", "pricing") else "overview"
    active_period = period if period in gw.PERIOD_SPANS else "30d"

    if active_tab == "llm_costs":
        body = await _build_llm_costs(uid, active_period, cut=cut or "day")
    elif active_tab == "pricing":
        body = await _build_pricing_schema_view(ctx)
    else:
        body = await _build_analytics_overview(ctx, active_period)

    return ui.Stack(
        direction="v",
        gap=3,
        children=[_analytics_subtab_bar(active_tab, active_period), body],
        className="p-3 max-w-5xl mx-auto",
    )
