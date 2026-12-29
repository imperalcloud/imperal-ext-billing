"""Unit & UI-contract tests for Billing v2.11.0 Analytics, Ledger, Routing, Handlers & Manifest."""
from __future__ import annotations

import json
import os
from unittest.mock import AsyncMock, patch

import pytest

from conftest import make_ctx

import handlers
import handlers_money
import handlers_payment
import panels
import panels_analytics
import panels_dashboard
import panels_ledger
from fixtures_redesign import (
    SAMPLE_LEDGER_DETAIL,
    SAMPLE_LEDGER_PAGE,
    SAMPLE_LEDGER_SUMMARY_APP,
    SAMPLE_LEDGER_SUMMARY_CAT,
    SAMPLE_LEDGER_SUMMARY_TURN,
    SAMPLE_SPEND,
    SAMPLE_TOPUP_CONFIG,
    SAMPLE_WALLET,
    assert_valid_ui_tree,
    walk_nodes,
    walk_strings,
)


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

    assert_valid_ui_tree(tree)
    text = " ".join(walk_strings(tree))
    assert "Daily Credit Spend" in text
    assert "Breakdown by Category" in text
    assert "Breakdown by Extension & System" in text
    assert "Top Turns by Cost" in text
    assert "AI Model (Work)" in text
    assert "turn_abc_1" in text
    nodes = list(walk_nodes(tree))
    assert any(n["type"] == "Chart" for n in nodes)


@pytest.mark.asyncio
async def test_analytics_degrades_honestly_when_gateway_unreachable():
    ctx = make_ctx()
    with patch("gateway_billing.get_spend", new=AsyncMock(return_value=None)), \
         patch("gateway_billing.get_ledger_summary", new=AsyncMock(return_value=None)):
        tree = await panels_analytics.build_analytics_section(ctx, tab="overview", period="30d")

    assert_valid_ui_tree(tree)
    text = " ".join(walk_strings(tree))
    assert "temporarily unavailable" in text.lower()


@pytest.mark.asyncio
async def test_ledger_section_filters_pagination_and_drilldown_wire():
    ctx = make_ctx()
    with patch("gateway_billing.get_ledger", new=AsyncMock(return_value=SAMPLE_LEDGER_PAGE)), \
         patch("gateway_billing.get_ledger_summary", new=AsyncMock(return_value=SAMPLE_LEDGER_SUMMARY_CAT)):
        tree = await panels_ledger.build_ledger_section(ctx, period="30d")

    assert_valid_ui_tree(tree)
    text = " ".join(walk_strings(tree))
    assert "Credit Ledger & Activity Log" in text
    assert "AI Model (Work)" in text
    assert "Export CSV" in text
    assert "Older Entries" in text or "Next" in text
    nodes = list(walk_nodes(tree))
    tables = [n for n in nodes if n["type"] == "DataTable"]
    assert len(tables) == 1
    assert tables[0]["props"]["on_row_click"]["params"]["view"] == "ledger_entry"


@pytest.mark.asyncio
async def test_ledger_entry_detail_shows_calls_and_refunds():
    ctx = make_ctx()
    detail_with_byollm = {
        **SAMPLE_LEDGER_DETAIL,
        "calls": [
            SAMPLE_LEDGER_DETAIL["calls"][0],
            {
                "call_id": "call_byollm_1", "at": "2026-12-29T16:14:59Z",
                "model": "gpt-4o-custom-byollm", "provider": "openai",
                "purpose": "turn", "kind": "work", "surface": "terminal",
                "fresh_in": 500, "cache_read": 0, "cache_write_5m": 0, "cache_write_1h": 0,
                "out": 120, "cost_usd": 0.0, "credits": 0, "byollm": True, "cancelled": False,
            },
        ],
    }
    with patch("gateway_billing.get_ledger_entry", new=AsyncMock(return_value=detail_with_byollm)):
        tree = await panels_ledger.build_ledger_entry_detail(ctx, entry_id=9001, period="30d")

    assert_valid_ui_tree(tree)
    text = " ".join(walk_strings(tree))
    assert "9001" in text
    assert "Imperal AI" in text
    assert "claude-sonnet-4-6" not in text
    assert "gpt-4o-custom-byollm" in text
    assert "Refund" in text or "20" in text


@pytest.mark.asyncio
async def test_sidebar_has_clean_seven_section_navigation():
    ctx = make_ctx()
    tree = await panels.billing_sidebar(ctx, active="topup")
    assert_valid_ui_tree(tree)
    text = " ".join(walk_strings(tree))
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
        assert_valid_ui_tree(t)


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
    assert_valid_ui_tree(res.ui)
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
