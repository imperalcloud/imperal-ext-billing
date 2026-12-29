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

log = logging.getLogger("ext.billing.panels_topup")


def _confirm(action, message: str):
    """Attach a frontend confirmation prompt to a ui.Call."""
    action.params["confirm"] = message
    return action


def _fmt_credits(n: int | float | None) -> str:
    return f"{int(n or 0):,}"


def _fmt_usd(cents: int) -> str:
    dollars = cents / 100.0
    if cents % 100 == 0:
        return f"${cents // 100:,}"
    return f"${dollars:,.2f}"


def _short_credits(n: int) -> str:
    if n >= 1_000_000:
        val = f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".")
        return f"{val}M"
    if n >= 1_000:
        val = f"{n / 1_000:.1f}".rstrip("0").rstrip(".")
        return f"{val}K"
    return str(n)


def _format_default_card(cards: list[Any]) -> str:
    if not cards:
        return ""
    card = next((c for c in cards if getattr(c, "is_default", False)), cards[0])
    last4 = getattr(card, "last4", "") or ""
    brand = (getattr(card, "brand", "") or "Card").title()
    if last4:
        return f"{brand} ···· {last4}"
    if brand.lower() == "link":
        return "Stripe Link"
    return brand


def _parse_preset_tokens(raw: Any, catalog: pp.TopUpCatalog) -> int:
    try:
        val = int(str(raw).strip())
        if val > 0:
            return val
    except (TypeError, ValueError):
        pass
    if catalog.tiers:
        # Prefer 10k or 20k preset as the calm default
        for preferred in (20_000, 10_000):
            if any(t.tokens == preferred for t in catalog.tiers):
                return preferred
        return catalog.tiers[min(1, len(catalog.tiers) - 1)].tokens
    return 10_000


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
        balance = int(bal_obj.balance or 0)
        purchased = 0
        sub_bal = 0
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


def _build_balance_hero(state: dict[str, Any], period: str) -> Any:
    """Clean top balance strip: current credits, bucket split, today/month spend, quick links."""
    if not state["available"]:
        return ui.Alert(
            title="Balance unavailable",
            message="Could not reach the billing gateway right now. Refresh in a moment.",
            type="warning",
        )

    balance = state["balance"]
    cap = state["cap"]
    plan_label = state["plan"].title()
    pct = min(100, int(round(100 * balance / cap))) if cap > 0 else 100
    bar_color = "green" if pct > 40 else ("yellow" if pct > 15 else "red")

    balance_desc = (
        f"Purchased: {_fmt_credits(state['purchased_balance'])} · Plan: {_fmt_credits(state['subscription_balance'])}"
        if state["has_split"]
        else f"Plan: {plan_label}"
    )

    stats = ui.Stats(columns=4, children=[
        ui.Stat(
            label="Available Balance",
            value=_fmt_credits(balance),
            icon="Zap",
            color="green" if balance > 0 else "red",
            description=balance_desc,
        ),
        ui.Stat(
            label="Spent Today",
            value=f"-{_fmt_credits(state['spent_today'])}" if state["spend_live"] else "0",
            icon="Clock",
            color="blue",
            description=f"Local day ({state['timezone']})",
        ),
        ui.Stat(
            label="Spent This Month",
            value=f"-{_fmt_credits(state['spent_month'])}" if state["spend_live"] else "0",
            icon="TrendingDown",
            color="purple",
            description="Canonical ledger spend",
        ),
        ui.Stat(
            label="Active Plan",
            value=plan_label,
            icon="Layers",
            color="gray",
            description=(f"Monthly cap: {_fmt_credits(cap)}" if cap > 0 else "No fixed cap"),
        ),
    ])

    children: list[Any] = [stats]

    if cap > 0:
        children.append(ui.Progress(
            value=pct,
            color=bar_color,
            label=f"Balance vs monthly allowance ({_fmt_credits(balance)} / {_fmt_credits(cap)} credits)",
            show_value=True,
        ))
        if pct <= 15:
            children.append(ui.Alert(
                title="Low credit balance",
                message="Your balance is below 15%. Pick a pack below or enable auto top-up to keep running uninterrupted.",
                type="warning",
            ))

    quick_links = ui.Stack(direction="h", gap=1, wrap=True, children=[
        ui.Button(
            "View Analytics & Breakdown",
            icon="TrendingUp",
            size="sm",
            variant="ghost",
            on_click=ui.Call(
                "__panel__dashboard",
                section="analytics", tab="overview", period=period,
                view="", event_id="", entry_id="", app_id="",
                filter_app="", filter_type="", filter_category="", filter_op="",
                cursor="", turn_id="", offset=0,
            ),
        ),
        ui.Button(
            "Open Full Ledger",
            icon="BookOpen",
            size="sm",
            variant="ghost",
            on_click=ui.Call(
                "__panel__dashboard",
                section="ledger", tab="overview", period=period,
                view="", event_id="", entry_id="", app_id="",
                filter_app="", filter_type="", filter_category="", filter_op="",
                cursor="", turn_id="", offset=0,
            ),
        ),
        ui.Button(
            "Manage Plan",
            icon="Layers",
            size="sm",
            variant="ghost",
            on_click=ui.Call(
                "__panel__dashboard",
                section="plan", tab="overview", period=period,
                view="", event_id="", entry_id="", app_id="",
                filter_app="", filter_type="", filter_category="", filter_op="",
                cursor="", turn_id="", offset=0,
            ),
        ),
    ])
    children.append(quick_links)

    return ui.Card(
        title="Credit Balance",
        subtitle="Purchased credits never expire · Plan allowance refills on renewal",
        content=ui.Stack(direction="v", gap=2, children=children),
    )


def _build_buy_credits_card(
    catalog: pp.TopUpCatalog,
    selected_tokens: int,
    selected_provider_id: str,
    cards: list[Any],
    period: str,
) -> Any:
    """Dead-simple 3-step token purchase card: Amount -> Payment Method -> Pay."""
    provider = catalog.get_provider(selected_provider_id)
    active_provider_id = provider.id if provider else (selected_provider_id or catalog.default_provider_id)
    price_cents = catalog.cents_for_tokens(selected_tokens)
    price_str = _fmt_usd(price_cents)
    rate_str = f"{catalog.token_rate:,} credits = $1"

    has_saved = bool(cards)
    default_card_label = _format_default_card(cards)
    mode = pp.resolve_topup_mode(provider, has_saved_method=has_saved)

    children: list[Any] = []

    # ── Step 1: Pick amount (instant preset pills) ──
    preset_buttons = []
    for tier in catalog.tiers:
        is_sel = tier.tokens == selected_tokens
        preset_buttons.append(ui.Button(
            f"{_short_credits(tier.tokens)} - {tier.label}",
            size="sm",
            variant="primary" if is_sel else "secondary",
            on_click=ui.Call(
                "__panel__dashboard",
                section="topup",
                period=period,
                preset_tokens=tier.tokens,
                provider=active_provider_id,
            ),
        ))

    children.append(ui.Text("1. Choose how many credits to add", variant="body"))
    children.append(ui.Stack(direction="h", gap=1, wrap=True, children=preset_buttons))

    # ── Step 2: Modular payment provider picker (only interactive pills when >1, clear badge when 1) ──
    children.append(ui.Divider())
    children.append(ui.Text("2. Choose payment method", variant="body"))

    if len(catalog.providers) > 1:
        prov_buttons = []
        for p in catalog.providers:
            is_sel = p.id == active_provider_id
            prov_buttons.append(ui.Button(
                p.label,
                icon=p.icon,
                size="sm",
                variant="primary" if is_sel else "secondary",
                on_click=ui.Call(
                    "__panel__dashboard",
                    section="topup",
                    period=period,
                    preset_tokens=selected_tokens,
                    provider=p.id,
                ),
            ))
        children.append(ui.Stack(direction="h", gap=1, wrap=True, children=prov_buttons))
    elif len(catalog.providers) == 1:
        only = catalog.providers[0]
        children.append(ui.Stack(direction="h", gap=1, wrap=True, children=[
            ui.Badge(only.label, color="blue"),
            ui.Badge(f"Default: {default_card_label}", color="green") if default_card_label else ui.Badge("Checkout card entry", color="gray"),
        ]))
    else:
        children.append(ui.Stack(direction="h", gap=1, wrap=True, children=[
            ui.Badge(f"Default card: {default_card_label}", color="green") if default_card_label else ui.Badge("Card & wallet checkout", color="blue"),
        ]))

    # Clear status line explaining how this payment will execute
    if mode == "off_session" and default_card_label:
        method_note = f"Instant charge to {default_card_label} ({provider.label if provider else 'Card'})."
    elif mode == "redirect":
        method_note = f"{provider.label if provider else 'Provider'} opens a secure checkout link to complete payment."
    elif mode == "manual":
        method_note = f"{provider.label if provider else 'Provider'} settles via invoice."
    else:
        method_note = "Opens secure checkout to enter your card or wallet and credit your balance immediately."

    children.append(ui.Text(method_note, variant="caption"))

    # ── Step 3: Checkout summary + Form (supports custom token input + instant pay) ──
    children.append(ui.Divider())
    children.append(ui.KeyValue(columns=3, items=[
        {"key": "Selected pack", "value": f"{_fmt_credits(selected_tokens)} credits"},
        {"key": "Total to pay", "value": price_str},
        {"key": "Rate", "value": rate_str},
    ]))

    # Form options include all catalog presets + current selected value if custom
    select_options = [
        {"value": str(t.tokens), "label": f"{t.tokens:,} credits - {t.label}"}
        for t in catalog.tiers
    ]
    if not any(t.tokens == selected_tokens for t in catalog.tiers):
        select_options.insert(0, {
            "value": str(selected_tokens),
            "label": f"{selected_tokens:,} credits - {price_str}",
        })

    form_fields: list[Any] = [
        ui.Select(
            param_name="tokens",
            label="Credit pack",
            value=str(selected_tokens),
            options=select_options,
        ),
        ui.Input(
            param_name="custom_tokens",
            label="Or enter exact credit amount (optional)",
            placeholder=f"e.g. 15000 (min {catalog.min_tokens:,}, max {catalog.max_tokens:,})",
            type="number",
            value="",
            description=f"Leave empty to buy the selected pack above. Rate: {rate_str}.",
        ),
    ]

    if catalog.providers:
        form_fields.append(ui.Select(
            param_name="provider",
            label="Payment provider",
            value=active_provider_id,
            options=[
                {
                    "value": p.id,
                    "label": f"{p.label}" + (" (Default)" if p.id == catalog.default_provider_id else ""),
                }
                for p in catalog.providers
            ],
        ))

    if mode == "modal_checkout":
        # User has no saved card on an embedded-elements provider -> make the native checkout modal the hero CTA
        primary_modal_btn = ui.Button(
            f"Pay {price_str} for {_fmt_credits(selected_tokens)} credits",
            icon="CreditCard",
            variant="primary",
            size="md",
            on_click=ui.Call(
                "__topup__",
                tokens=selected_tokens,
                price_cents=price_cents,
                provider=active_provider_id,
            ),
        )
        manage_btn = ui.Button(
            "Manage Payment Methods",
            icon="Settings",
            variant="ghost",
            size="sm",
            on_click=ui.Call("__panel__dashboard", section="payment_methods", period=period),
        )
        children.append(ui.Stack(direction="h", gap=2, wrap=True, children=[primary_modal_btn, manage_btn]))
        children.append(ui.Text(
            "Want a custom credit amount? Open the checkout dialog above or type an amount below once a card is saved.",
            variant="caption",
        ))
    else:
        submit_label = (
            f"Pay {price_str} - Get {_fmt_credits(selected_tokens)} credits"
            if mode == "off_session"
            else f"Continue with {provider.label if provider else 'Provider'} ({price_str})"
        )
        buy_form = ui.Form(
            children=form_fields,
            action="buy_tokens",
            submit_label=submit_label,
        )
        buy_form.props["confirm"] = (
            f"Confirm credit purchase? Charged at {rate_str}"
            + (f" via {default_card_label}." if mode == "off_session" and default_card_label else ".")
        )
        children.append(buy_form)

        # Always offer the interactive modal checkout for paying with a new card / wallet
        children.append(ui.Stack(direction="h", gap=2, wrap=True, children=[
            ui.Button(
                "Pay with another card / checkout modal",
                icon="CreditCard",
                variant="secondary",
                size="sm",
                on_click=ui.Call(
                    "__topup__",
                    tokens=selected_tokens,
                    price_cents=price_cents,
                    provider=active_provider_id,
                ),
            ),
            ui.Button(
                "Manage saved cards",
                icon="Wallet",
                variant="ghost",
                size="sm",
                on_click=ui.Call("__panel__dashboard", section="payment_methods", period=period),
            ),
        ]))

    return ui.Card(
        title="Buy Credits",
        subtitle=f"Simple pay-as-you-go top-up · {rate_str} · Credits never expire",
        content=ui.Stack(direction="v", gap=2, children=children),
    )


async def _build_auto_topup_card(ctx, catalog: pp.TopUpCatalog) -> Any:
    """Compact auto top-up configuration card."""
    at = await ctx.billing.get_auto_topup()
    enabled = bool(getattr(at, "enabled", False))
    recharge = int(getattr(at, "recharge_tokens", 20_000) or 20_000)
    threshold = int(getattr(at, "threshold_pct", 10) or 10)

    recharge_choices = sorted({20_000, 50_000, 100_000, recharge})
    recharge_options = [
        {"value": str(n), "label": f"{n:,} credits ({_fmt_usd(catalog.cents_for_tokens(n))})"}
        for n in recharge_choices
    ]
    threshold_choices = sorted({10, 15, 20, 30, threshold})
    threshold_options = [
        {"value": str(p), "label": f"When balance drops below {p}%"}
        for p in threshold_choices
    ]

    at_form = ui.Form(
        children=[
            ui.Toggle(param_name="enabled", label="Enable automatic top-up", value=enabled),
            ui.Select(
                param_name="recharge_tokens",
                label="Recharge amount",
                value=str(recharge),
                options=recharge_options,
            ),
            ui.Select(
                param_name="threshold_pct",
                label="Trigger threshold",
                value=str(threshold),
                options=threshold_options,
            ),
        ],
        action="set_auto_topup",
        submit_label="Save auto top-up",
    )
    at_form.props["confirm"] = (
        "Save auto top-up settings? When enabled, your default payment method is charged automatically when your balance drops below the threshold."
    )

    return ui.Card(
        title="Auto Top-Up",
        subtitle="Never pause mid-task - automatically recharge when balance gets low",
        content=ui.Stack(direction="v", gap=2, children=[
            ui.Stack(direction="h", gap=1, children=[
                ui.Badge("Active" if enabled else "Off", color="green" if enabled else "gray"),
                ui.Text(
                    f"Auto-adds {recharge:,} credits below {threshold}%"
                    if enabled else "Manual top-up only",
                    variant="caption",
                ),
            ]),
            at_form,
        ]),
    )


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

    selected_tokens = _parse_preset_tokens(preset_tokens, catalog)
    selected_provider_id = (provider or "").strip().lower() or catalog.default_provider_id

    hero_card = _build_balance_hero(state, period)
    buy_card = _build_buy_credits_card(catalog, selected_tokens, selected_provider_id, cards, period)
    auto_card = await _build_auto_topup_card(ctx, catalog)

    return ui.Stack(
        direction="v",
        gap=3,
        children=[hero_card, buy_card, auto_card],
        className="p-3 max-w-5xl mx-auto",
    )


async def build_providers_overview_card(ctx):
    """Modular Payment Providers capability matrix for the Payment Methods section.

    Dynamically reflects every enabled payment rail advertised by imperal-auth-gateway
    (cards, wallets, crypto, bank/invoice) with zero vendor hardcoding.
    """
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
        rows.append(
            {
                "provider": f"{p.label} (Default)" if is_def else p.label,
                "kind": p.kind.title(),
                "flow": p.flow.replace("_", " ").title(),
                "capabilities": ", ".join(caps) if caps else "Top-Ups",
                "currencies": ", ".join(c.upper() for c in p.capabilities.currencies),
            }
        )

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
