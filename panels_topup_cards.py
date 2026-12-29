"""Billing · Top-Up UI cards (balance hero, buy-credits checkout card, auto top-up).

Split from panels_topup.py to keep every module cleanly under 300 lines and
100% compliant with the worker's R8 DUI parameter contract.
"""
from __future__ import annotations

from typing import Any

from imperal_sdk import ui

import payment_providers as pp


def fmt_credits(n: int | float | None) -> str:
    return f"{int(n or 0):,}"


def fmt_usd(cents: int) -> str:
    if cents % 100 == 0:
        return f"${cents // 100:,}"
    return f"${cents / 100.0:,.2f}"


def short_credits(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}".rstrip("0").rstrip(".") + "K"
    return str(n)


def format_default_card(cards: list[Any]) -> str:
    if not cards:
        return ""
    card = next((c for c in cards if getattr(c, "is_default", False)), cards[0])
    last4 = getattr(card, "last4", "") or ""
    brand = (getattr(card, "brand", "") or "Card").title()
    if last4:
        return f"{brand} ···· {last4}"
    return "Stripe Link" if brand.lower() == "link" else brand


def _nav_section(section: str, period: str) -> Any:
    return ui.Call(
        "__panel__dashboard",
        section=section, tab="overview", period=period,
        view="", event_id="", entry_id="", app_id="",
        filter_app="", filter_type="", filter_category="", filter_op="",
        cursor="", turn_id="", offset=0,
    )


def build_balance_hero(state: dict[str, Any], period: str) -> Any:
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

    balance_sub = (
        f"Purchased: {fmt_credits(state['purchased_balance'])} · Plan: {fmt_credits(state['subscription_balance'])}"
        if state["has_split"]
        else f"Plan: {plan_label}"
    )

    stats = ui.Stats(columns=4, children=[
        ui.Stat(
            label="Available Balance",
            value=fmt_credits(balance),
            icon="Zap",
            color="green" if balance > 0 else "red",
            trend=balance_sub,
        ),
        ui.Stat(
            label="Spent Today",
            value=f"-{fmt_credits(state['spent_today'])}" if state["spend_live"] else "0",
            icon="Clock",
            color="blue",
            trend=f"Local day ({state['timezone']})",
        ),
        ui.Stat(
            label="Spent This Month",
            value=f"-{fmt_credits(state['spent_month'])}" if state["spend_live"] else "0",
            icon="TrendingDown",
            color="purple",
            trend="Canonical ledger spend",
        ),
        ui.Stat(
            label="Active Plan",
            value=plan_label,
            icon="Layers",
            color="gray",
            trend=f"Cap: {fmt_credits(cap)}" if cap > 0 else "No fixed cap",
        ),
    ])

    children: list[Any] = [stats]
    if cap > 0:
        children.append(ui.Progress(
            value=pct,
            color=bar_color,
            label=f"Balance vs monthly allowance ({fmt_credits(balance)} / {fmt_credits(cap)} credits · {pct}%)",
        ))
        if pct <= 15:
            children.append(ui.Alert(
                title="Low credit balance",
                message="Your balance is below 15%. Pick a pack below or enable auto top-up to keep running uninterrupted.",
                type="warning",
            ))

    children.append(ui.Stack(direction="h", gap=1, wrap=True, children=[
        ui.Button("View Analytics & Breakdown", icon="TrendingUp", size="sm", variant="ghost",
                  on_click=_nav_section("analytics", period)),
        ui.Button("Open Full Ledger", icon="BookOpen", size="sm", variant="ghost",
                  on_click=_nav_section("ledger", period)),
        ui.Button("Manage Plan", icon="Layers", size="sm", variant="ghost",
                  on_click=_nav_section("plan", period)),
    ]))

    return ui.Card(
        title="Credit Balance",
        subtitle="Purchased credits never expire · Plan allowance refills on renewal",
        content=ui.Stack(direction="v", gap=2, children=children),
    )


def build_buy_credits_card(
    catalog: pp.TopUpCatalog,
    selected_tokens: int,
    selected_provider_id: str,
    cards: list[Any],
    period: str,
    *,
    amount_error: str | None = None,
) -> Any:
    """Dead-simple 3-step token purchase card: Amount -> Payment Method -> Pay."""
    provider = catalog.get_provider(selected_provider_id)
    active_provider_id = provider.id if provider else (selected_provider_id or catalog.default_provider_id)
    price_cents = catalog.cents_for_tokens(selected_tokens)
    price_str = fmt_usd(price_cents)
    rate_str = f"{catalog.token_rate:,} credits = $1"

    default_card_label = format_default_card(cards)
    mode = pp.resolve_topup_mode(provider, has_saved_method=bool(cards))
    children: list[Any] = []

    preset_buttons = [
        ui.Button(
            f"{short_credits(t.tokens)} - {t.label}",
            size="sm",
            variant="primary" if t.tokens == selected_tokens else "secondary",
            on_click=ui.Call(
                "__panel__dashboard", section="topup", period=period,
                preset_tokens=t.tokens, provider=active_provider_id,
            ),
        )
        for t in catalog.tiers
    ]
    children.append(ui.Text("1. Choose how many credits to add", variant="body"))
    children.append(ui.Stack(direction="h", gap=1, wrap=True, children=preset_buttons))
    children.append(ui.Text(
        f"Or enter custom amount ({fmt_usd(catalog.custom_min_cents)} - {fmt_usd(catalog.custom_max_cents)}, e.g. $150 or 150000):",
        variant="caption",
    ))
    children.append(ui.Input(
        param_name="preset_tokens",
        placeholder="Type $ amount (e.g. $150) or credits (e.g. 150000) and press Enter",
        value="",
        on_submit=ui.Call("__panel__dashboard", section="topup", period=period, provider=active_provider_id),
    ))
    if amount_error:
        children.append(ui.Alert(title="Check custom amount", message=amount_error, type="warning"))

    children.append(ui.Divider())
    children.append(ui.Text("2. Choose payment method", variant="body"))

    if len(catalog.providers) > 1:
        prov_buttons = [
            ui.Button(
                p.label, icon=p.icon, size="sm",
                variant="primary" if p.id == active_provider_id else "secondary",
                on_click=ui.Call(
                    "__panel__dashboard", section="topup", period=period,
                    preset_tokens=selected_tokens, provider=p.id,
                ),
            )
            for p in catalog.providers
        ]
        children.append(ui.Stack(direction="h", gap=1, wrap=True, children=prov_buttons))
    elif len(catalog.providers) == 1:
        only = catalog.providers[0]
        children.append(ui.Stack(direction="h", gap=1, wrap=True, children=[
            ui.Badge(only.label, color="blue"),
            ui.Badge(f"Default: {default_card_label}", color="green") if default_card_label
            else ui.Badge("Checkout card entry", color="gray"),
        ]))
    else:
        children.append(ui.Stack(direction="h", gap=1, wrap=True, children=[
            ui.Badge(f"Default card: {default_card_label}", color="green") if default_card_label
            else ui.Badge("Card & wallet checkout", color="blue"),
        ]))

    if mode == "off_session" and default_card_label:
        method_note = f"Instant charge to {default_card_label} ({provider.label if provider else 'Card'})."
    elif mode == "redirect":
        method_note = f"{provider.label if provider else 'Provider'} opens a secure checkout link to complete payment."
    elif mode == "manual":
        method_note = f"{provider.label if provider else 'Provider'} settles via invoice."
    else:
        method_note = "Opens secure checkout to enter your card or wallet and credit your balance immediately."
    children.append(ui.Text(method_note, variant="caption"))

    children.append(ui.Divider())
    children.append(ui.KeyValue(columns=3, items=[
        {"key": "Selected pack", "value": f"{fmt_credits(selected_tokens)} credits"},
        {"key": "Total to pay", "value": price_str},
        {"key": "Rate", "value": rate_str},
    ]))

    select_options = [{"value": str(t.tokens), "label": f"{t.tokens:,} credits - {t.label}"} for t in catalog.tiers]
    if not any(t.tokens == selected_tokens for t in catalog.tiers):
        select_options.insert(0, {"value": str(selected_tokens), "label": f"{selected_tokens:,} credits - {price_str}"})

    form_fields: list[Any] = [
        ui.Text("Credit pack", variant="caption"),
        ui.Select(param_name="tokens", placeholder="Select credit pack", value=str(selected_tokens), options=select_options),
        ui.Text(f"Or enter custom $ / credits (optional - rate {rate_str})", variant="caption"),
        ui.Input(
            param_name="custom_tokens",
            placeholder=f"e.g. $150 or 150000 (min {catalog.min_tokens:,}, max {catalog.max_tokens:,})",
            value="",
        ),
    ]
    if catalog.providers:
        form_fields.append(ui.Text("Payment provider", variant="caption"))
        form_fields.append(ui.Select(
            param_name="provider", placeholder="Select payment provider", value=active_provider_id,
            options=[
                {"value": p.id, "label": p.label + (" (Default)" if p.id == catalog.default_provider_id else "")}
                for p in catalog.providers
            ],
        ))

    if mode == "modal_checkout":
        primary_modal_btn = ui.Button(
            f"Pay {price_str} for {fmt_credits(selected_tokens)} credits",
            icon="CreditCard", variant="primary", size="md",
            on_click=ui.Call("__topup__", tokens=selected_tokens, price_cents=price_cents, provider=active_provider_id),
        )
        manage_btn = ui.Button(
            "Manage Payment Methods", icon="Settings", variant="ghost", size="sm",
            on_click=ui.Call("__panel__dashboard", section="payment_methods", period=period),
        )
        children.append(ui.Stack(direction="h", gap=2, wrap=True, children=[primary_modal_btn, manage_btn]))
        children.append(ui.Text("Pick any preset or enter a custom $ / credit amount above, then click Pay.", variant="caption"))
    else:
        submit_label = (
            f"Pay {price_str} - Get {fmt_credits(selected_tokens)} credits"
            if mode == "off_session"
            else f"Continue with {provider.label if provider else 'Provider'} ({price_str})"
        )
        buy_form = ui.Form(children=form_fields, action="buy_tokens", submit_label=submit_label)
        buy_form.props["confirm"] = (
            f"Confirm credit purchase? Charged at {rate_str}"
            + (f" via {default_card_label}." if mode == "off_session" and default_card_label else ".")
        )
        children.append(buy_form)
        children.append(ui.Stack(direction="h", gap=2, wrap=True, children=[
            ui.Button(
                "Pay with another card / checkout modal", icon="CreditCard", variant="secondary", size="sm",
                on_click=ui.Call("__topup__", tokens=selected_tokens, price_cents=price_cents, provider=active_provider_id),
            ),
            ui.Button(
                "Manage saved cards", icon="Wallet", variant="ghost", size="sm",
                on_click=ui.Call("__panel__dashboard", section="payment_methods", period=period),
            ),
        ]))

    return ui.Card(
        title="Buy Credits",
        subtitle=f"Simple pay-as-you-go top-up · {rate_str} · Credits never expire",
        content=ui.Stack(direction="v", gap=2, children=children),
    )
