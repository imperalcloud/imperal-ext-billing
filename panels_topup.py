"""Billing · Main page - dead-simple credit balance, token purchase & modular payment providers.

Single source of truth:
  - Balance & bucket split (purchased vs subscription): gateway /v1/billing/wallet (+ SDK fallback)
  - Local-day spending (today & this month): gateway /v1/billing/spend
  - Token rate, preset tiers & enabled payment providers: gateway /v1/billing/topup-config
    and /v1/billing/payment-providers (zero vendor hardcode; PayPal, Cryptomus, etc.
    appear automatically when enabled on the gateway)
"""
from __future__ import annotations

import logging
from typing import Any

from imperal_sdk import ui

import account_data as ad
import gateway_billing as gw
import payment_providers as pp
from panels_topup_cards import (
    build_balance_hero,
    build_buy_credits_card,
    fmt_credits as _fmt_credits,
    fmt_usd as _fmt_usd,
    format_default_card as _format_default_card,
    short_credits as _short_credits,
)

log = logging.getLogger("ext.billing.panels_topup")


def _default_preset_tokens(catalog: pp.TopUpCatalog) -> int:
    if catalog.tiers:
        for preferred in (20_000, 10_000):
            if any(t.tokens == preferred for t in catalog.tiers):
                return preferred
        return catalog.tiers[min(1, len(catalog.tiers) - 1)].tokens
    return 10_000


def _parse_preset_tokens(raw: Any, catalog: pp.TopUpCatalog) -> tuple[int, str | None]:
    """Parse preset button value or user-typed custom amount (USD or credits)."""
    default_tok = _default_preset_tokens(catalog)
    parsed, err = ad.parse_credit_amount(raw, catalog.token_rate)
    if err:
        return default_tok, err
    if parsed is None:
        return default_tok, None
    if parsed < catalog.min_tokens or parsed > catalog.max_tokens:
        return default_tok, (
            f"Amount must be between {catalog.min_tokens:,} ({_fmt_usd(catalog.custom_min_cents)}) "
            f"and {catalog.max_tokens:,} ({_fmt_usd(catalog.custom_max_cents)}) credits."
        )
    return parsed, None


async def _load_balance_and_spend(ctx) -> dict[str, Any]:
    """Read live wallet split + local-timezone spend from gateway, degrading safely to SDK."""
    wallet = await gw.get_wallet_detail(ctx)
    spend = await gw.get_spend(ctx)

    bal_obj = None
    try:
        bal_obj = await ctx.billing.get_balance()
    except Exception as exc:
        log.debug("SDK get_balance fallback skipped: %s", exc)

    if isinstance(wallet, dict) and "balance" in wallet:
        balance = int(wallet.get("balance") or 0)
        raw_purchased = wallet.get("purchased")
        if raw_purchased is None:
            raw_purchased = wallet.get("purchased_balance")
        raw_sub = wallet.get("sub")
        if raw_sub is None:
            raw_sub = wallet.get("subscription_balance")
        purchased = int(raw_purchased or 0)
        sub_bal = int(raw_sub or 0)
        plan = str(wallet.get("plan") or getattr(bal_obj, "plan", "free") or "free")
        cap = int(wallet.get("cap") or getattr(bal_obj, "cap", 0) or 0)
        available = True
    elif bal_obj is not None and not ad.balance_unavailable(bal_obj):
        balance, purchased, sub_bal = int(bal_obj.balance or 0), 0, 0
        plan = str(bal_obj.plan or "free")
        cap = int(bal_obj.cap or 0)
        available = True
    else:
        balance, purchased, sub_bal, plan, cap, available = 0, 0, 0, "unknown", 0, False

    totals = (spend or {}).get("totals") if isinstance(spend, dict) else {}
    return {
        "available": available,
        "balance": balance,
        "purchased_balance": purchased,
        "subscription_balance": sub_bal,
        "has_split": isinstance(wallet, dict) and any(
            k in wallet for k in ("purchased", "sub", "purchased_balance", "subscription_balance")
        ),
        "plan": plan,
        "cap": cap,
        "spent_today": int((totals or {}).get("today") or 0),
        "spent_month": int((totals or {}).get("month") or 0),
        "spend_live": isinstance(spend, dict) and isinstance(spend.get("totals"), dict),
        "timezone": str((spend or {}).get("timezone") or "UTC"),
    }


async def build_topup_home(
    ctx,
    *,
    preset_tokens: Any = None,
    provider: str = "",
    period: str = "30d",
):
    """Main Billing page: Balance hero + Dead-simple Buy Credits + Compact Auto Top-Up."""
    state = await _load_balance_and_spend(ctx)
    catalog = await pp.load_topup_catalog(ctx)
    try:
        cards = await ctx.billing.list_payment_methods()
    except Exception as exc:
        log.warning("list_payment_methods failed on topup home: %s", exc)
        cards = []

    selected_tokens, amount_error = _parse_preset_tokens(preset_tokens, catalog)
    selected_provider_id = (provider or "").strip().lower() or catalog.default_provider_id

    hero_card = build_balance_hero(state, period)
    buy_card = build_buy_credits_card(
        catalog, selected_tokens, selected_provider_id, cards, period, amount_error=amount_error,
    )
    auto_card = await build_auto_topup_card(ctx, catalog)

    return ui.Stack(
        direction="v",
        gap=3,
        children=[hero_card, buy_card, auto_card],
        className="p-3 max-w-5xl mx-auto",
    )


async def build_providers_overview_card(ctx):
    """Modular Payment Providers capability matrix for the Payment Methods section."""
    catalog = await pp.load_topup_catalog(ctx)
    if not catalog.providers:
        return ui.Alert(
            title="Payment providers unavailable",
            message="Could not load enabled payment providers from the gateway right now.",
            type="warning",
        )

    rows = []
    for p in catalog.providers:
        caps = []
        if p.capabilities.topup:
            caps.append("Top-Ups")
        if p.capabilities.subscriptions:
            caps.append("Subscriptions")
        if p.capabilities.saved_methods:
            caps.append("Saved Cards")
        if p.capabilities.auto_topup:
            caps.append("Auto Top-Up")
        if p.capabilities.billing_portal:
            caps.append("Billing Portal")
        is_def = p.id == catalog.default_provider_id or p.is_default
        rows.append({
            "provider": f"{p.label} (Default)" if is_def else p.label,
            "kind": p.kind.title(),
            "flow": p.flow.replace("_", " ").title(),
            "capabilities": ", ".join(caps) if caps else "Top-Ups",
            "currencies": ", ".join(c.upper() for c in p.capabilities.currencies),
        })

    return ui.Card(
        title="Enabled Payment Providers",
        subtitle="Modular payment rails advertised live by the gateway - new methods (PayPal, Cryptomus, etc.) appear automatically",
        content=ui.DataTable(
            columns=[
                ui.DataColumn(key="provider", label="Provider", width="24%"),
                ui.DataColumn(key="kind", label="Type", width="12%"),
                ui.DataColumn(key="flow", label="Checkout Flow", width="18%"),
                ui.DataColumn(key="capabilities", label="Capabilities", width="34%"),
                ui.DataColumn(key="currencies", label="Currencies", width="12%"),
            ],
            rows=rows,
        ),
    )


async def build_auto_topup_card(ctx, catalog: pp.TopUpCatalog) -> Any:
    """Compact auto top-up configuration card."""
    at = await ctx.billing.get_auto_topup()
    enabled = bool(getattr(at, "enabled", False))
    recharge = int(getattr(at, "recharge_tokens", 20_000) or 20_000)
    threshold = int(getattr(at, "threshold_pct", 10) or 10)

    recharge_options = [
        {"value": str(n), "label": f"{n:,} credits ({_fmt_usd(catalog.cents_for_tokens(n))})"}
        for n in sorted({20_000, 50_000, 100_000, 250_000, recharge})
    ]
    threshold_options = [
        {"value": str(p), "label": f"When balance drops below {p}%"}
        for p in sorted({10, 15, 20, 30, threshold})
    ]
    at_form = ui.Form(
        children=[
            ui.Toggle(param_name="enabled", label="Enable automatic top-up", value=enabled),
            ui.Text("Recharge amount", variant="caption"),
            ui.Select(param_name="recharge_tokens", placeholder="Recharge amount", value=str(recharge), options=recharge_options),
            ui.Text("Trigger threshold", variant="caption"),
            ui.Select(param_name="threshold_pct", placeholder="Trigger threshold", value=str(threshold), options=threshold_options),
        ],
        action="set_auto_topup",
        submit_label="Save auto top-up",
    )
    at_form.props["confirm"] = (
        "Save auto top-up settings? When enabled, your default payment method is charged automatically "
        "when your balance drops below the threshold."
    )
    return ui.Card(
        title="Auto Top-Up",
        subtitle="Never pause mid-task - automatically recharge when balance gets low",
        content=ui.Stack(direction="v", gap=2, children=[
            ui.Stack(direction="h", gap=1, children=[
                ui.Badge("Active" if enabled else "Off", color="green" if enabled else "gray"),
                ui.Text(
                    f"Auto-adds {recharge:,} credits below {threshold}%" if enabled else "Manual top-up only",
                    variant="caption",
                ),
            ]),
            at_form,
        ]),
    )
