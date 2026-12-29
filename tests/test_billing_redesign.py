"""Unit & UI-contract tests for Billing v2.11.0 core data layer and Buy Credits home page."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest

from conftest import make_ctx, StubBilling
from imperal_sdk.types.models import PaymentMethod

import gateway_billing as gw
import payment_providers as pp
import panels_topup
from fixtures_redesign import (
    SAMPLE_PROVIDERS_MULTI,
    SAMPLE_SPEND,
    SAMPLE_TOPUP_CONFIG,
    SAMPLE_WALLET,
    assert_valid_ui_tree,
    walk_nodes,
    walk_strings,
)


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


@pytest.mark.asyncio
async def test_topup_home_with_saved_card_and_multi_providers():
    card = PaymentMethod(id="pm_1", type="card", brand="visa", last4="4242", exp_month=12, exp_year=2028, is_default=True)
    ctx = make_ctx(billing=StubBilling(cards=[card]))

    with patch("gateway_billing.get_wallet_detail", new=AsyncMock(return_value=SAMPLE_WALLET)), \
         patch("gateway_billing.get_spend", new=AsyncMock(return_value=SAMPLE_SPEND)), \
         patch("gateway_billing.get_topup_config", new=AsyncMock(return_value=SAMPLE_TOPUP_CONFIG)):
        tree = await panels_topup.build_topup_home(ctx, preset_tokens="20000", provider="stripe")

    assert_valid_ui_tree(tree)
    text = " ".join(walk_strings(tree))
    assert "123,000" in text
    assert "Purchased: 83,000" in text
    assert "PayPal" in text
    assert "Cryptomus" in text
    assert "Visa" in text and "4242" in text
    nodes = list(walk_nodes(tree))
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

    assert_valid_ui_tree(tree)
    nodes = list(walk_nodes(tree))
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

    assert_valid_ui_tree(tree)
    nodes = list(walk_nodes(tree))
    forms = [n for n in nodes if n["type"] == "Form" and n["props"].get("action") == "buy_tokens"]
    assert len(forms) == 1
    assert "Cryptomus" in (forms[0]["props"].get("submit_label") or "")


@pytest.mark.asyncio
async def test_providers_overview_card_lists_all_enabled_rails():
    ctx = make_ctx()
    with patch("gateway_billing.get_topup_config", new=AsyncMock(return_value=SAMPLE_TOPUP_CONFIG)):
        card = await panels_topup.build_providers_overview_card(ctx)

    assert_valid_ui_tree(card)
    text = " ".join(walk_strings(card))
    assert "Stripe" in text
    assert "PayPal" in text
    assert "Cryptomus" in text
    assert "USDT" in text
