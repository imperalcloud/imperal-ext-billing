"""Billing · Left panel - clean, human-first navigation sidebar."""
from __future__ import annotations

import logging
from imperal_sdk import ui
from imperal_sdk.ui.base import UINode
from app import ext

log = logging.getLogger("billing")

_SECTIONS = [
    {"id": "topup", "label": "Buy Credits", "icon": "Zap"},
    {"id": "analytics", "label": "Analytics & Breakdown", "icon": "TrendingUp"},
    {"id": "ledger", "label": "Ledger & Log", "icon": "ArrowRightLeft"},
    {"id": "plan", "label": "Plan & Access", "icon": "LayoutDashboard"},
    {"id": "payment_methods", "label": "Payment Methods", "icon": "CreditCard"},
    {"id": "invoices", "label": "Invoices & Receipts", "icon": "Receipt"},
    {"id": "profile", "label": "Billing Profile", "icon": "Building2"},
]

_SECTION_ALIASES = {
    "": "topup",
    "home": "topup",
    "credits": "topup",
    "topup": "topup",
    "analytics": "analytics",
    "ledger": "ledger",
    "log": "ledger",
    "transactions": "ledger",
    "plan": "plan",
    "account": "plan",
    "overview": "plan",
    "payment_methods": "payment_methods",
    "invoices": "invoices",
    "profile": "profile",
}


def _nav_item(sec: dict, active: str, period: str) -> UINode:
    props = {
        "id": sec["id"],
        "title": sec["label"],
        "icon": sec["icon"],
        "on_click": ui.Call(
            "__panel__dashboard",
            section=sec["id"],
            tab="overview",
            period=period,
            view="",
            entry_id="",
            event_id="",
            app_id="",
            category="",
            filter_category="",
            filter_app="",
            filter_op="",
            filter_type="",
            turn_id="",
            cursor="",
            offset=0,
        ),
    }
    if sec["id"] == active:
        props["selected"] = True
    return UINode(type="ListItem", props=props)


@ext.panel(
    "sidebar",
    slot="left",
    title="Billing",
    icon="Wallet",
    default_width=240,
    min_width=200,
    max_width=320,
    refresh="on_event:billing.deduct,billing.credit",
)
async def billing_sidebar(ctx, section: str = "topup", period: str = "30d", **kwargs):
    """Clean navigation sidebar - Buy Credits first, then Analytics, Ledger, Plan, Payments, Invoices, Profile."""
    current_section = _SECTION_ALIASES.get((section or "").strip().lower(), "topup")
    items = [_nav_item(s, current_section, period) for s in _SECTIONS]
    root = ui.List(items=items)
    root.props["auto_action"] = ui.Call(
        "__panel__dashboard",
        section=current_section,
        tab="overview",
        period=period,
        view="",
        entry_id="",
        event_id="",
        app_id="",
        category="",
        filter_category="",
        filter_app="",
        filter_op="",
        filter_type="",
        turn_id="",
        cursor="",
        offset=0,
    )
    return root
