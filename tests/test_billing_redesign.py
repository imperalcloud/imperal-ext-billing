"""Comprehensive unit & UI-contract tests for Billing v2.11.0 redesign.

Covers:
  - Single-source gateway client (gateway_billing.py)
  - Modular payment provider catalog & execution mode resolution (payment_providers.py)
  - Buy Credits main page (panels_topup.py) - presets, custom input, multi-provider rails, __topup__ contract
  - Unified Analytics & Breakdown (panels_analytics.py) - spend, category/app/turn drill-down, pricing schema
  - Canonical Ledger & Activity Log (panels_ledger.py) - filters, keyset cursor pagination, entry detail drill-down
  - Sidebar & Center Dashboard routing (panels.py, panels_dashboard.py)
  - Modular handlers (buy_tokens, list_payment_providers, get_ledger, get_ledger_summary, export_csv)
  - Manifest & UI-tree serialization + zero em/en-dash guard
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest

from conftest import make_ctx, StubBilling
from imperal_sdk.types.models import PaymentMethod, BalanceInfo
from imperal_sdk.ui.base import UINode

import gateway_billing as gw
import payment_providers as pp
import panels
import panels_dashboard
import panels_topup
import panels_analytics
import panels_ledger
import handlers_money
import handlers_payment
import handlers


# ─── Helpers ──────────────────────────────────────────────────────────── #


def _walk_nodes(node):
    """Yield every serialized UINode dict {type, props} in a declarative UI tree."""
    if isinstance(node, UINode):
        node = node.to_dict()
    if isinstance(node, dict):
        if "type" in node and isinstance(node.get("props"), dict):
            yield node
        for v in node.values():
            yield from _walk_nodes(v)
    elif isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk_nodes(item)


def _walk_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, UINode):
        yield from _walk_strings(obj.to_dict())
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _walk_strings(v)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            yield from _walk_strings(item)


def _assert_valid_ui_tree(node):
    assert isinstance(node, UINode)
    serialized = json.dumps(node.to_dict())
    assert len(serialized) > 20
    for s in _walk_strings(node):
        assert "\u2014" not in s, f"Long em-dash found in UI text: {s!r}"
        assert "\u2013" not in s, f"Long en-dash found in UI text: {s!r}"


# ─── Canonical Gateway Sample Payloads ────────────────────────────────── #

SAMPLE_PROVIDERS_MULTI = [
    {
        "id": "stripe",
        "label": "Card & Wallet (Stripe)",
        "kind": "card",
        "flow": "embedded_elements",
        "enabled": True,
        "is_default": True,
        "capabilities": {
            "topup": True,
            "subscriptions": True,
            "saved_methods": True,
            "off_session": True,
            "auto_topup": True,
            "setup_intent": True,
            "billing_portal": True,
            "refunds": True,
            "currencies": ["usd"],
        },
        "client_config": {},
    },
    {
        "id": "paypal",
        "label": "PayPal",
        "kind": "wallet",
        "flow": "redirect",
        "enabled": True,
        "is_default": False,
        "capabilities": {
            "topup": True,
            "subscriptions": False,
            "saved_methods": False,
            "off_session": False,
            "auto_topup": False,
            "setup_intent": False,
            "billing_portal": False,
            "refunds": True,
            "currencies": ["usd"],
        },
        "client_config": {},
    },
    {
        "id": "cryptomus",
        "label": "Cryptomus (Crypto)",
        "kind": "crypto",
        "flow": "invoice",
        "enabled": True,
        "is_default": False,
        "capabilities": {
            "topup": True,
            "subscriptions": False,
            "saved_methods": False,
            "off_session": False,
            "auto_topup": False,
            "setup_intent": False,
            "billing_portal": False,
            "refunds": False,
            "currencies": ["usd", "usdt"],
        },
        "client_config": {},
    },
]

SAMPLE_TOPUP_CONFIG = {
    "publishable_key": "pk_test_123",
    "tiers": [
        {"tokens": 5000, "price_cents": 500, "label": "$5"},
        {"tokens": 20000, "price_cents": 2000, "label": "$20"},
        {"tokens": 50000, "price_cents": 5000, "label": "$50"},
    ],
    "custom_min_cents": 100,
    "custom_max_cents": 100000,
    "token_rate": 1000,
    "providers": SAMPLE_PROVIDERS_MULTI,
}

SAMPLE_WALLET = {
    "balance": 123000,
    "sub": 40000,
    "purchased": 83000,
    "plan": "pro",
    "cap": 250000,
    "included_tokens": 50000,
}

SAMPLE_SPEND = {
    "series": [
        {"day": "2026-12-27", "credits": 1200},
        {"day": "2026-12-28", "credits": 2400},
        {"day": "2026-12-29", "credits": 850},
    ],
    "totals": {"today": 850, "yesterday": 2400, "month": 18400, "all": 94200},
    "from": "2026-12-01",
    "to": "2026-12-29",
    "timezone": "Europe/Kyiv",
}

SAMPLE_LEDGER_SUMMARY_CAT = {
    "group_by": "category",
    "from": "2026-12-01",
    "to": "2026-12-29",
    "timezone": "Europe/Kyiv",
    "items": [
        {
            "key": "model/work",
            "label": "AI Model (Work)",
            "kind": "spend",
            "amount": -14200,
            "rows": 32,
            "calls": 88,
            "cost_usd": 14.2,
            "provider_cost_usd": 0.0,
        },
        {
            "key": "apps/tasks/create_task/write",
            "label": "Tasks - create_task",
            "kind": "spend",
            "amount": -4200,
            "rows": 14,
        },
        {
            "key": "topups",
            "label": "Credit Top-Ups",
            "kind": "income",
            "amount": 50000,
            "rows": 1,
        },
    ],
    "total": {"amount": 31600, "rows": 47},
}

SAMPLE_LEDGER_SUMMARY_APP = {
    "group_by": "app",
    "from": "2026-12-01",
    "to": "2026-12-29",
    "timezone": "Europe/Kyiv",
    "items": [
        {"key": "__llm__", "amount": -14200, "rows": 32},
        {"key": "tasks", "amount": -4200, "rows": 14},
    ],
    "total": {"amount": -18400, "rows": 46},
}

SAMPLE_LEDGER_SUMMARY_TURN = {
    "group_by": "turn",
    "from": "2026-12-01",
    "to": "2026-12-29",
    "timezone": "Europe/Kyiv",
    "items": [
        {"key": "turn_abc_1", "amount": -620, "rows": 3},
        {"key": "turn_abc_2", "amount": -310, "rows": 2},
    ],
    "total": {"amount": -930, "rows": 5},
}

SAMPLE_LEDGER_PAGE = {
    "items": [
        {
            "id": 9001,
            "event_id": "evt_9001",
            "at": "2026-12-29T16:15:00Z",
            "amount": -420,
            "category": "model/work",
            "category_path": ["model", "work"],
            "label": "AI Model (Work)",
            "kind": "spend",
            "op": "charge",
            "reason": "llm",
            "app_id": "__llm__",
            "tool_name": None,
            "action_type": None,
            "description": "Turn model batch",
            "turn_id": "turn_abc_1",
            "of_key": None,
        },
        {
            "id": 9000,
            "event_id": "evt_9000",
            "at": "2026-12-28T10:00:00Z",
            "amount": 50000,
            "category": "topups",
            "category_path": ["topups"],
            "label": "Credit Top-Ups",
            "kind": "income",
            "op": "credit",
            "reason": "topup",
            "app_id": None,
            "tool_name": None,
            "action_type": None,
            "description": "Stripe top-up $50",
            "turn_id": None,
            "of_key": None,
        },
    ],
    "next_cursor": "cur_page_2",
    "page_size": 50,
    "timezone": "Europe/Kyiv",
}

SAMPLE_LEDGER_DETAIL = {
    **SAMPLE_LEDGER_PAGE["items"][0],
    "parent": None,
    "refunds": [
        {
            "id": 9002,
            "event_id": "evt_9002",
            "at": "2026-12-29T16:16:00Z",
            "amount": 20,
            "category": "refunds/model/work",
            "label": "Refund - AI Model",
            "kind": "refund",
            "op": "refund",
        }
    ],
    "refunded": 20,
    "calls": [
        {
            "call_id": "call_1",
            "at": "2026-12-29T16:14:58Z",
            "model": "claude-sonnet-4-6",
            "provider": "anthropic",
            "purpose": "turn",
            "kind": "work",
            "surface": "terminal",
            "fresh_in": 1200,
            "cache_read": 8000,
            "cache_write_5m": 0,
            "cache_write_1h": 0,
            "out": 450,
            "cost_usd": 0.042,
            "credits": 420,
            "byollm": False,
            "cancelled": False,
        }
    ],
    "calls_total": {"credits": 420, "cost_usd": 0.042},
    "earnings": None,
}


# ─── 1. Gateway Client & Period Helpers ──────────────────────────────── #


def test_period_to_date_range_inclusive_bounds():
    fixed_now = datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc)
    assert gw.period_to_date_range("today", "UTC", now=fixed_now) == ("2026-12-29", "2026-12-29")
    assert gw.period_to_date_range("7d", "UTC", now=fixed_now) == ("2026-12-23", "2026-12-29")
    assert gw.period_to_date_range("30d", "UTC", now=fixed_now) == ("2026-11-30", "2026-12-29")
    assert gw.period_to_date_range("all", "UTC", now=fixed_now) == (None, None)


def test_gateway_auth_headers_attaches_acting_user():
    ctx = make_ctx(imperal_id="imp_u_42")
    ctx.billing._headers = lambda: {"X-Service-Token": "svc_tok"}
    hdrs = gw._auth_headers(ctx, require_user=True)
    assert hdrs == {"X-Service-Token": "svc_tok", "X-Acting-User": "imp_u_42"}


# ─── 2. Modular Payment Providers Catalog ────────────────────────────── #


@pytest.mark.asyncio
async def test_load_topup_catalog_parses_live_multi_provider_config():
    ctx = make_ctx()
    with patch("gateway_billing.get_topup_config", new=AsyncMock(return_value=SAMPLE_TOPUP_CONFIG)):
        catalog = await pp.load_topup_catalog(ctx)

    assert catalog.live is True
    assert catalog.token_rate == 1000
    assert catalog.default_provider_id == "stripe"
    assert [p.id for p in catalog.providers] == ["stripe", "paypal", "cryptomus"]
    assert catalog.cents_for_tokens(15000) == 1500
    assert len(catalog.tiers) >= 3


@pytest.mark.asyncio
async def test_load_topup_catalog_degrades_gracefully_when_gateway_down():
    ctx = make_ctx()
    with patch("gateway_billing.get_topup_config", new=AsyncMock(return_value=None)), \
         patch("gateway_billing.get_payment_providers", new=AsyncMock(return_value=None)):
        catalog = await pp.load_topup_catalog(ctx)

    assert catalog.live is False
    assert catalog.token_rate > 0
    assert len(catalog.tiers) >= 3


def test_resolve_topup_mode_is_purely_capability_driven():
    stripe_p = pp.parse_provider(SAMPLE_PROVIDERS_MULTI[0])
    paypal_p = pp.parse_provider(SAMPLE_PROVIDERS_MULTI[1])
    crypto_p = pp.parse_provider(SAMPLE_PROVIDERS_MULTI[2])
    manual_p = pp.parse_provider({"id": "wire", "label": "Wire", "flow": "manual", "enabled": True})

    assert pp.resolve_topup_mode(stripe_p, has_saved_method=True) == "off_session"
    assert pp.resolve_topup_mode(stripe_p, has_saved_method=False) == "modal_checkout"
    assert pp.resolve_topup_mode(paypal_p, has_saved_method=True) == "redirect"
    assert pp.resolve_topup_mode(crypto_p, has_saved_method=False) == "redirect"
    assert pp.resolve_topup_mode(manual_p, has_saved_method=False) == "manual"


# ─── 3. Main Page: Dead-Simple Token Top-Up & Modular Providers ──────── #


@pytest.mark.asyncio
async def test_topup_home_with_saved_card_and_multi_providers():
    card = PaymentMethod(id="pm_1", type="card", brand="visa", last4="4242", exp_month=12, exp_year=2028, is_default=True)
    ctx = make_ctx(billing=StubBilling(cards=[card]))

    with patch("gateway_billing.get_wallet_detail", new=AsyncMock(return_value=SAMPLE_WALLET)), \
         patch("gateway_billing.get_spend", new=AsyncMock(return_value=SAMPLE_SPEND)), \
         patch("gateway_billing.get_topup_config", new=AsyncMock(return_value=SAMPLE_TOPUP_CONFIG)):
        tree = await panels_topup.build_topup_home(ctx, preset_tokens="20000", provider="stripe")

    _assert_valid_ui_tree(tree)
    text = " ".join(_walk_strings(tree))
    assert "123,000" in text
    assert "Purchased: 83,000" in text
    assert "PayPal" in text
    assert "Cryptomus" in text
    assert "Visa" in text and "4242" in text
    # Form for instant off-session purchase + modal button for new card must both exist
    nodes = list(_walk_nodes(tree))
    forms = [n for n in nodes if n["type"] == "Form" and n["props"].get("action") == "buy_tokens"]
    assert len(forms) == 1
    topup_calls = [
        n for n in nodes
        if n["type"] == "Button"
        and isinstance(n["props"].get("on_click"), dict)
        and n["props"]["on_click"].get("function") == "__topup__"
    ]
    assert len(topup_calls) >= 1
    params = topup_calls[0]["props"]["on_click"].get("params") or {}
    assert params.get("tokens") == 20000
    assert params.get("price_cents") == 2000
    assert params.get("provider") == "stripe"


@pytest.mark.asyncio
async def test_topup_home_without_saved_card_uses_modal_checkout_cta():
    ctx = make_ctx(billing=StubBilling(cards=[]))
    with patch("gateway_billing.get_wallet_detail", new=AsyncMock(return_value=SAMPLE_WALLET)), \
         patch("gateway_billing.get_spend", new=AsyncMock(return_value=SAMPLE_SPEND)), \
         patch("gateway_billing.get_topup_config", new=AsyncMock(return_value=SAMPLE_TOPUP_CONFIG)):
        tree = await panels_topup.build_topup_home(ctx, preset_tokens="50000", provider="stripe")

    _assert_valid_ui_tree(tree)
    nodes = list(_walk_nodes(tree))
    modal_btns = [
        n for n in nodes
        if n["type"] == "Button"
        and isinstance(n["props"].get("on_click"), dict)
        and n["props"]["on_click"].get("function") == "__topup__"
    ]
    assert len(modal_btns) == 1
    params = modal_btns[0]["props"]["on_click"].get("params") or {}
    assert params["tokens"] == 50000
    assert params["price_cents"] == 5000


@pytest.mark.asyncio
async def test_topup_home_redirect_provider_uses_buy_tokens_form():
    ctx = make_ctx(billing=StubBilling(cards=[]))
    with patch("gateway_billing.get_wallet_detail", new=AsyncMock(return_value=SAMPLE_WALLET)), \
         patch("gateway_billing.get_spend", new=AsyncMock(return_value=SAMPLE_SPEND)), \
         patch("gateway_billing.get_topup_config", new=AsyncMock(return_value=SAMPLE_TOPUP_CONFIG)):
        tree = await panels_topup.build_topup_home(ctx, preset_tokens="20000", provider="cryptomus")

    _assert_valid_ui_tree(tree)
    nodes = list(_walk_nodes(tree))
    forms = [n for n in nodes if n["type"] == "Form" and n["props"].get("action") == "buy_tokens"]
    assert len(forms) == 1
    assert "Cryptomus" in (forms[0]["props"].get("submit_label") or "")


@pytest.mark.asyncio
async def test_providers_overview_card_lists_all_enabled_rails():
    ctx = make_ctx()
    with patch("gateway_billing.get_topup_config", new=AsyncMock(return_value=SAMPLE_TOPUP_CONFIG)):
        card = await panels_topup.build_providers_overview_card(ctx)

    _assert_valid_ui_tree(card)
    text = " ".join(_walk_strings(card))
    assert "Stripe" in text
    assert "PayPal" in text
    assert "Cryptomus" in text
    assert "USDT" in text


# ─── 4. Analytics & Breakdown (Single Source of Truth) ───────────────── #


@pytest.mark.asyncio
async def test_analytics_overview_renders_chart_and_all_breakdowns():
    ctx = make_ctx()

    async def fake_summary(_ctx, *, group_by="category", **_kw):
        return {
            "category": SAMPLE_LEDGER_SUMMARY_CAT,
            "app": SAMPLE_LEDGER_SUMMARY_APP,
            "turn": SAMPLE_LEDGER_SUMMARY_TURN,
        }[group_by]

    with patch("gateway_billing.get_spend", new=AsyncMock(return_value=SAMPLE_SPEND)), \
         patch("gateway_billing.get_ledger_summary", new=AsyncMock(side_effect=fake_summary)):
        tree = await panels_analytics.build_analytics_section(ctx, tab="overview", period="30d")

    _assert_valid_ui_tree(tree)
    text = " ".join(_walk_strings(tree))
    assert "Daily Credit Spend" in text
    assert "Breakdown by Category" in text
    assert "Breakdown by Extension & System" in text
    assert "Top Turns by Cost" in text
    assert "AI Model (Work)" in text
    assert "turn_abc_1" in text
    nodes = list(_walk_nodes(tree))
    assert any(n["type"] == "Chart" for n in nodes)


@pytest.mark.asyncio
async def test_analytics_degrades_honestly_when_gateway_unreachable():
    ctx = make_ctx()
    with patch("gateway_billing.get_spend", new=AsyncMock(return_value=None)), \
         patch("gateway_billing.get_ledger_summary", new=AsyncMock(return_value=None)):
        tree = await panels_analytics.build_analytics_section(ctx, tab="overview", period="30d")

    _assert_valid_ui_tree(tree)
    text = " ".join(_walk_strings(tree))
    assert "temporarily unavailable" in text.lower()


# ─── 5. Canonical Ledger & Activity Log + Drill-Down ─────────────────── #


@pytest.mark.asyncio
async def test_ledger_section_filters_pagination_and_drilldown_wire():
    ctx = make_ctx()
    with patch("gateway_billing.get_ledger", new=AsyncMock(return_value=SAMPLE_LEDGER_PAGE)), \
         patch("gateway_billing.get_ledger_summary", new=AsyncMock(return_value=SAMPLE_LEDGER_SUMMARY_CAT)):
        tree = await panels_ledger.build_ledger_section(ctx, period="30d")

    _assert_valid_ui_tree(tree)
    text = " ".join(_walk_strings(tree))
    assert "Credit Ledger & Activity Log" in text
    assert "AI Model (Work)" in text
    assert "Export CSV" in text
    assert "Older Entries" in text or "Next" in text
    nodes = list(_walk_nodes(tree))
    tables = [n for n in nodes if n["type"] == "DataTable"]
    assert len(tables) == 1
    assert tables[0]["props"]["on_row_click"]["params"]["view"] == "ledger_entry"


@pytest.mark.asyncio
async def test_ledger_entry_detail_shows_calls_and_refunds():
    ctx = make_ctx()
    with patch("gateway_billing.get_ledger_entry", new=AsyncMock(return_value=SAMPLE_LEDGER_DETAIL)):
        tree = await panels_ledger.build_ledger_entry_detail(ctx, entry_id=9001, period="30d")

    _assert_valid_ui_tree(tree)
    text = " ".join(_walk_strings(tree))
    assert "9001" in text
    assert "claude-sonnet-4-6" in text
    assert "Refund" in text or "20" in text


# ─── 6. Sidebar & Dashboard Routing (All 7 Sections + Drill-Down) ────── #


@pytest.mark.asyncio
async def test_sidebar_has_clean_seven_section_navigation():
    ctx = make_ctx()
    tree = await panels.billing_sidebar(ctx, active="topup")
    _assert_valid_ui_tree(tree)
    text = " ".join(_walk_strings(tree))
    for label in ("Buy Credits", "Analytics", "Ledger", "Plan", "Payment Methods", "Invoices", "Profile"):
        assert label in text


@pytest.mark.asyncio
async def test_dashboard_routes_topup_analytics_ledger_and_entry_drilldown():
    ctx = make_ctx()
    with patch("gateway_billing.get_wallet_detail", new=AsyncMock(return_value=SAMPLE_WALLET)), \
         patch("gateway_billing.get_spend", new=AsyncMock(return_value=SAMPLE_SPEND)), \
         patch("gateway_billing.get_topup_config", new=AsyncMock(return_value=SAMPLE_TOPUP_CONFIG)), \
         patch("gateway_billing.get_ledger", new=AsyncMock(return_value=SAMPLE_LEDGER_PAGE)), \
         patch("gateway_billing.get_ledger_summary", new=AsyncMock(return_value=SAMPLE_LEDGER_SUMMARY_CAT)), \
         patch("gateway_billing.get_ledger_entry", new=AsyncMock(return_value=SAMPLE_LEDGER_DETAIL)):
        t_home = await panels_dashboard.billing_dashboard(ctx, section="topup")
        t_analytics = await panels_dashboard.billing_dashboard(ctx, section="analytics", period="7d")
        t_ledger = await panels_dashboard.billing_dashboard(ctx, section="ledger", filter_category="model/work")
        t_entry = await panels_dashboard.billing_dashboard(ctx, section="ledger", view="ledger_entry", entry_id="9001")

    for t in (t_home, t_analytics, t_ledger, t_entry):
        _assert_valid_ui_tree(t)


# ─── 7. Modular Handlers & Manifest Contract ─────────────────────────── #


@pytest.mark.asyncio
async def test_buy_tokens_live_gateway_redirect_and_custom_amount():
    ctx = make_ctx()
    ctx.billing._gateway_url = "http://gateway.test"
    redirect_resp = {
        "payment_intent_id": "pay_crypto_1",
        "provider": "cryptomus",
        "succeeded": False,
        "requires_action": False,
        "redirect_url": "https://pay.cryptomus.com/invoice/abc",
    }
    with patch("gateway_billing.get_topup_config", new=AsyncMock(return_value=SAMPLE_TOPUP_CONFIG)), \
         patch("gateway_billing.create_topup_charge", new=AsyncMock(return_value=redirect_resp)) as mock_charge:
        res = await handlers_money.fn_buy_tokens(
            ctx,
            handlers_money.BuyTokensParams(tokens=5000, custom_tokens="15k", provider="cryptomus"),
        )

    assert res.status == "success"
    assert res.data.tokens == 15000
    assert res.data.price_cents == 1500
    assert res.data.provider == "cryptomus"
    assert res.data.redirect_url == "https://pay.cryptomus.com/invoice/abc"
    assert res.ui is not None
    _assert_valid_ui_tree(res.ui)
    mock_charge.assert_awaited_once()
    assert mock_charge.call_args.kwargs["off_session"] is False


@pytest.mark.asyncio
async def test_new_read_handlers_providers_ledger_summary_and_csv():
    ctx = make_ctx()
    with patch("gateway_billing.get_topup_config", new=AsyncMock(return_value=SAMPLE_TOPUP_CONFIG)):
        r_prov = await handlers_payment.fn_list_payment_providers(ctx, handlers_payment.EmptyParams())
    assert r_prov.status == "success"
    assert r_prov.data.total == 3
    assert r_prov.data.default_provider == "stripe"

    with patch("gateway_billing.get_ledger", new=AsyncMock(return_value=SAMPLE_LEDGER_PAGE)):
        r_led = await handlers_payment.fn_get_ledger(ctx, handlers_payment.LedgerQueryParams(period="30d"))
    assert r_led.status == "success"
    assert r_led.data.total == 2
    assert r_led.data.next_cursor == "cur_page_2"

    with patch("gateway_billing.get_ledger_summary", new=AsyncMock(return_value=SAMPLE_LEDGER_SUMMARY_CAT)):
        r_sum = await handlers_payment.fn_get_ledger_summary(ctx, handlers_payment.LedgerSummaryParams(group_by="category"))
    assert r_sum.status == "success"
    assert r_sum.data.total == 3

    csv_body = "at,category,amount\n2026-12-29T16:15:00Z,model/work,-420\n"
    with patch("gateway_billing.export_ledger_csv", new=AsyncMock(return_value=csv_body)):
        r_csv = await handlers.fn_export_csv(ctx, handlers.ExportCsvParams(period="30d"))
    assert r_csv.status == "success"
    assert r_csv.data.count == 1
    assert "model/work" in r_csv.data.csv


def test_manifest_is_valid_v2_11_and_registers_all_new_tools():
    manifest_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "imperal.json")
    with open(manifest_path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    assert manifest["version"] == "2.11.0"
    tool_names = {t["name"] for t in manifest.get("tools", [])}
    for required in ("buy_tokens", "list_payment_providers", "get_ledger", "get_ledger_summary", "export_csv"):
        assert required in tool_names, f"Missing tool {required} in imperal.json"
