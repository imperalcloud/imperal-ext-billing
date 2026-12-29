"""Billing · Center panel - Buy Credits home, Unified Analytics, Canonical Ledger, Plan & Payments.

Navigation architecture (single source of truth via imperal-auth-gateway):
  1. "topup" (default main page): Balance hero + dead-simple credit purchase + modular payment providers + Auto Top-Up
  2. "analytics": Local-day spend chart, category/extension/turn breakdown, K.3 LLM costs, live pricing schema
  3. "ledger": Canonical gateway ledger & activity log with filters, keyset pagination, CSV export, and entry drill-down
  4. "plan": Subscription tier management (Pro / Business / Free / Enterprise)
  5. "payment_methods": Modular payment provider matrix + saved cards + Billing Portal
  6. "invoices": Payment receipts and invoices history
  7. "profile": Company & tax billing profile
"""
from __future__ import annotations

import logging

from imperal_sdk import ui

from app import ext, _user_id, get_user_timezone
import panels_account as pa
from panels_topup import build_topup_home, build_providers_overview_card
from panels_analytics import build_analytics_section
from panels_ledger import build_ledger_section, build_ledger_entry_detail
from panels_views import _build_transaction_detail, _build_account_summary

log = logging.getLogger("billing")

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


def _clean_row_key(val: object) -> str:
    s = str(val or "").strip()
    return "" if s in ("", "-", "(none)") else s


@ext.panel(
    "dashboard",
    slot="center",
    title="Billing",
    icon="Wallet",
    center_overlay=True,  # federal v4.1.8 - chat shifts to 380px right rail
    refresh="on_event:billing.deduct,billing.credit",
)
async def billing_dashboard(
    ctx,
    section: str = "topup",
    tab: str = "overview",
    period: str = "30d",
    preset_tokens: str = "",
    provider: str = "",
    category: str = "",
    filter_category: str = "",
    filter_app: str = "",
    filter_op: str = "",
    filter_type: str = "",
    turn_id: str = "",
    cursor: str = "",
    entry_id: str = "",
    offset: int = 0,
    view: str = "",
    event_id: str = "",
    app_id: str = "",
    **kwargs,
):
    """Center panel router for the unified Billing experience."""
    uid = _user_id(ctx)
    eff_category = _clean_row_key(filter_category) or _clean_row_key(category)
    eff_app = _clean_row_key(filter_app)
    eff_turn = _clean_row_key(turn_id)

    # DataTable on_row_click passes the clicked row dict inside kwargs["row"].
    row_data = kwargs.get("row")
    if isinstance(row_data, dict):
        if not entry_id and row_data.get("entry_id"):
            entry_id = _clean_row_key(row_data.get("entry_id"))
        if not event_id and row_data.get("event_id"):
            event_id = _clean_row_key(row_data.get("event_id"))
        if not app_id and row_data.get("app_id"):
            app_id = _clean_row_key(row_data.get("app_id"))
        if not eff_category:
            eff_category = (
                _clean_row_key(row_data.get("filter_category"))
                or _clean_row_key(row_data.get("category_key"))
            )
        if not eff_app:
            eff_app = (
                _clean_row_key(row_data.get("filter_app"))
                or _clean_row_key(row_data.get("app_key"))
            )
        if not eff_turn:
            eff_turn = (
                _clean_row_key(row_data.get("turn_id"))
                or _clean_row_key(row_data.get("turn_key"))
            )

    try:
        current_section = _SECTION_ALIASES.get((section or "").strip().lower(), "topup")
        eff_op = _clean_row_key(filter_op) or (
            _clean_row_key(filter_type) if current_section == "ledger" or tab == "transactions" else ""
        )

        # ── Section 1: Main Page - Buy Credits (default) ──
        if current_section == "topup":
            return await build_topup_home(
                ctx,
                preset_tokens=preset_tokens,
                provider=provider,
                period=period,
            )

        # ── Section 2: Unified Analytics & Breakdown ──
        if current_section == "analytics":
            if view == "account":
                return await _build_account_summary(ctx, period)
            if view == "extension" and app_id:
                return await build_ledger_section(
                    ctx,
                    period=period,
                    filter_app=app_id,
                )
            if view == "transaction" and event_id:
                tz = await get_user_timezone(ctx)
                return await _build_transaction_detail(event_id, period, tz=tz)
            if tab == "transactions":
                return await build_ledger_section(
                    ctx,
                    period=period,
                    filter_category=eff_category,
                    filter_app=eff_app,
                    filter_op=eff_op,
                    turn_id=eff_turn,
                    cursor=cursor,
                )
            return await build_analytics_section(
                ctx,
                tab=tab,
                period=period,
                cut=filter_type or "day",
            )

        # ── Section 3: Canonical Ledger & Activity Log ──
        if current_section == "ledger":
            tz = await get_user_timezone(ctx)
            if view in ("entry", "ledger_entry") and entry_id:
                return await build_ledger_entry_detail(
                    ctx,
                    entry_id,
                    period=period,
                    filter_category=eff_category,
                    filter_app=eff_app,
                    filter_op=eff_op,
                    turn_id=eff_turn,
                    cursor=cursor,
                    tz=tz,
                )
            if view == "transaction" and event_id:
                return await _build_transaction_detail(event_id, period, tz=tz)
            return await build_ledger_section(
                ctx,
                period=period,
                filter_category=eff_category,
                filter_app=eff_app,
                filter_op=eff_op,
                turn_id=eff_turn,
                cursor=cursor,
            )

        # ── Section 4: Plan & Subscription Management ──
        if current_section == "plan":
            sub_sections = await pa.build_subscription_section(ctx)
            return ui.Stack(
                direction="v",
                gap=3,
                children=[*sub_sections],
                className="p-3 max-w-4xl mx-auto",
            )

        # ── Section 5: Payment Methods & Modular Providers ──
        if current_section == "payment_methods":
            providers_card = await build_providers_overview_card(ctx)
            pm_sections = await pa.build_payment_methods_section(ctx)
            return ui.Stack(
                direction="v",
                gap=3,
                children=[providers_card, *pm_sections],
                className="p-3 max-w-4xl mx-auto",
            )

        # ── Section 6: Invoices & Receipts ──
        if current_section == "invoices":
            hist_sections = await pa.build_history_section(ctx)
            return ui.Stack(
                direction="v",
                gap=3,
                children=[*hist_sections],
                className="p-3 max-w-4xl mx-auto",
            )

        # ── Section 7: Billing Profile ──
        if current_section == "profile":
            prof_sections = await pa.build_profile_section(ctx)
            return ui.Stack(
                direction="v",
                gap=3,
                children=[*prof_sections],
                className="p-3 max-w-4xl mx-auto",
            )

        return await build_topup_home(ctx, preset_tokens=preset_tokens, provider=provider, period=period)

    except Exception as e:
        log.error("Dashboard error uid=%s section=%s tab=%s view=%s: %s", uid, section, tab, view, e)
        return ui.Alert(title="Billing error", message=str(e), type="error")
