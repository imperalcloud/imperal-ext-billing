"""Guarded money/destructive billing chat tools (Layer 2d).

action_type='write'/'destructive' ALONE arms the federal confirm-handshake
(kernel sets ctx._confirmation_actions; SDK guards.py intercepts the first
call). NO confirm logic here. All ctx.billing writes RAISE on gateway 4xx —
each is wrapped and translated to an actionable ActionResult.error."""
import logging
import httpx
from pydantic import BaseModel, Field

from app import chat, ActionResult
from models_account import (
    ChangePlanOutcome, PaymentMethodRemoved, PaymentMethodDefaultSet,
    TokenPurchaseOutcome,
)

log = logging.getLogger("ext.billing.money")

# Self-service plan changes are limited to Pro and Business. Free is reached only
# by cancelling (the plan reverts at period-end); Enterprise is contract-only.
# Mirrors the dropdown filter in panels_account._SELF_SERVICE_PLANS.
_SELF_SERVICE_PLANS = ("pro", "business")


def _blocked_plan_error(plan_id: str):
    """Return an ActionResult.error if `plan_id` is a NAMED plan that isn't
    self-service (free/enterprise/etc.); else None. Catalog UUIDs (which contain
    '-') pass through — the panel only ever sends Pro/Business ids, and the
    gateway is the final authority on those."""
    key = (plan_id or "").strip().lower()
    if not key or "-" in key or key in _SELF_SERVICE_PLANS:
        return None
    if key == "free":
        return ActionResult.error(
            "Downgrading to the Free plan isn't available here. To stop paying, "
            "cancel your plan — it stays active until the end of the period, then "
            "reverts to Free automatically.")
    if key == "enterprise":
        return ActionResult.error(
            "Enterprise is by agreement only — contact us and we'll set it up for you.")
    return ActionResult.error(
        f"Only Pro and Business can be switched to here — '{plan_id}' isn't a self-service plan.")


class ChangePlanParams(BaseModel):
    plan_id: str = Field(description="Target plan id (e.g. 'pro', 'business').")
    period: str = Field(default="monthly", description="Billing period: 'monthly' (default).")


class PaymentMethodIdParams(BaseModel):
    pm_id: str = Field(description="Stripe payment-method id of the card to remove.")


class BuyTokensParams(BaseModel):
    # Preset or explicit token count. Default keeps empty panel submits safe;
    # custom_tokens (when filled) overrides the preset selection.
    tokens: int = Field(default=10000, gt=0, description="How many credits to buy (preset or explicit).")
    custom_tokens: str = Field(
        default="",
        description="Optional custom credit amount typed by the user (overrides preset tokens).",
    )
    provider: str = Field(
        default="",
        description="Optional payment provider id (e.g. stripe, paypal, cryptomus). Empty = platform default.",
    )


def _detail(e: httpx.HTTPStatusError) -> str:
    try:
        return e.response.json().get("detail") or str(e)
    except Exception:
        return str(e)


async def _change_plan(ctx, plan_id: str, period: str) -> ActionResult:
    blocked = _blocked_plan_error(plan_id)
    if blocked is not None:
        return blocked
    try:
        r = await ctx.billing.change_plan(plan_id, period)
    except httpx.HTTPStatusError as e:
        msg = _detail(e)
        log.warning("change_plan %s failed: %s", plan_id, msg)
        if "from checkout" in msg:
            # Gateway 409: no active paid plan to change FROM — a first
            # subscription needs the card-capture checkout, which lives in the
            # billing panel (the Subscribe button opens it in the browser).
            return ActionResult.error(
                "You don't have a paid plan yet, so there's nothing to change — "
                "a first subscription takes one quick card step in checkout. "
                "Open the Billing panel and press Subscribe on the plan you want.")
        return ActionResult.error(msg)
    except Exception as e:
        return ActionResult.error(f"Could not change plan: {e}")
    data = ChangePlanOutcome(action=r.action, plan=r.plan, succeeded=r.succeeded,
                             requires_action=r.requires_action, effective_at=r.effective_at,
                             pending=r.pending)
    if r.requires_action:
        summary = f"Your bank needs to confirm the payment for {r.plan}. Open the billing panel to finish."
    elif r.pending:
        summary = f"Scheduled: you'll move to {r.plan} on {r.effective_at or 'your renewal date'}."
    else:
        summary = f"Done — you're on the {r.plan} plan now."
    return ActionResult.success(data=data, summary=summary)


@chat.function(
    "change_plan",
    action_type="write",
    effects=["update:subscription"],
    event="billing.plan_changed",
    data_model=ChangePlanOutcome,
    description=("Change the user's subscription to a different plan. Only Pro and Business "
                 "are self-service (Free is reached by cancelling; Enterprise is by contract). "
                 "The system charges a prorated upgrade immediately or schedules a downgrade "
                 "for period-end automatically. Confirmation gate fires first."),
)
async def fn_change_plan(ctx, params: ChangePlanParams) -> ActionResult:
    return await _change_plan(ctx, params.plan_id, params.period)


@chat.function(
    "upgrade_plan",
    action_type="write",
    effects=["update:subscription"],
    event="billing.plan_changed",
    data_model=ChangePlanOutcome,
    description=("Upgrade the user's subscription to a higher plan (Pro or Business — "
                 "Enterprise is by contract). The prorated difference is charged immediately "
                 "to the saved default card. Confirmation gate fires automatically; the user "
                 "must confirm first."),
)
async def fn_upgrade_plan(ctx, params: ChangePlanParams) -> ActionResult:
    return await _change_plan(ctx, params.plan_id, params.period)


@chat.function(
    "downgrade_plan",
    action_type="write",
    effects=["update:subscription"],
    event="billing.plan_changed",
    data_model=ChangePlanOutcome,
    description=("Schedule a downgrade to a lower paid plan (Pro), effective at the end of "
                 "the current period (no charge now; the user keeps what they paid for). To "
                 "drop to Free, cancel the plan instead. Confirmation gate fires automatically; "
                 "the user must confirm first."),
)
async def fn_downgrade_plan(ctx, params: ChangePlanParams) -> ActionResult:
    return await _change_plan(ctx, params.plan_id, params.period)


@chat.function(
    "remove_payment_method",
    action_type="destructive",
    effects=["delete:payment_method"],
    id_projection="pm_id",
    event="billing.payment_method_removed",
    data_model=PaymentMethodRemoved,
    description=("Remove a saved card. Blocked by the server if it is the only card "
                 "on an active paid plan. Confirmation gate fires automatically."),
)
async def fn_remove_payment_method(ctx, params: PaymentMethodIdParams) -> ActionResult:
    try:
        ok = await ctx.billing.remove_payment_method(params.pm_id)
    except httpx.HTTPStatusError as e:
        return ActionResult.error(_detail(e))
    except Exception as e:
        return ActionResult.error(f"Could not remove card: {e}")
    return ActionResult.success(data=PaymentMethodRemoved(pm_id=params.pm_id, removed=bool(ok)),
                                summary="Card removed." if ok else "Card not removed.")


@chat.function(
    "set_default_payment_method",
    action_type="write",
    effects=["update:payment_method"],
    id_projection="pm_id",
    event="billing.default_card_changed",
    data_model=PaymentMethodDefaultSet,
    description=("Set a saved card as the default for renewals and charges. "
                 "Confirmation gate fires automatically; the user must confirm first."),
)
async def fn_set_default_payment_method(ctx, params: PaymentMethodIdParams) -> ActionResult:
    try:
        ok = await ctx.billing.set_default_payment_method(params.pm_id)
    except httpx.HTTPStatusError as e:
        return ActionResult.error(_detail(e))
    except Exception as e:
        return ActionResult.error(f"Could not set default card: {e}")
    return ActionResult.success(data=PaymentMethodDefaultSet(pm_id=params.pm_id, is_default=bool(ok)),
                                summary="Default card updated." if ok else "Default card not changed.")


def _parse_requested_tokens(params) -> tuple[int | None, str | None]:
    """Resolve effective token count from custom_tokens (priority) or preset tokens."""
    raw_custom = str(getattr(params, "custom_tokens", "") or "").strip()
    if raw_custom:
        cleaned = raw_custom.replace(",", "").replace("_", "").replace(" ", "")
        if cleaned.lower().endswith("k") and cleaned[:-1].isdigit():
            val = int(cleaned[:-1]) * 1000
        elif cleaned.isdigit():
            val = int(cleaned)
        else:
            return None, f"Invalid custom credit amount: '{raw_custom}'. Enter a positive whole number (e.g. 15000)."
        if val <= 0:
            return None, "Credit amount must be greater than zero."
        return val, None
    val = int(getattr(params, "tokens", 10000) or 10000)
    if val <= 0:
        return None, "Credit amount must be greater than zero."
    return val, None


@chat.function(
    "buy_tokens",
    action_type="write",
    effects=["create:topup"],
    event="billing.topup_initiated",
    data_model=TokenPurchaseOutcome,
    description=(
        "Buy credits using the selected modular payment provider (or the platform default). "
        "Supports preset or custom credit amounts. Charges saved card off-session when supported, "
        "or returns a provider checkout/redirect link for redirect/invoice rails (PayPal, Cryptomus, etc.). "
        "Confirmation gate fires automatically; the user must confirm first."
    ),
)
async def fn_buy_tokens(ctx, params: BuyTokensParams) -> ActionResult:
    import account_data as ad
    import gateway_billing as gw
    import payment_providers as pp
    from imperal_sdk import ui

    tokens, err = _parse_requested_tokens(params)
    if err or tokens is None:
        return ActionResult.error(err or "Invalid credit amount.")

    req_provider = str(getattr(params, "provider", "") or "").strip().lower()
    has_live_gateway = bool(getattr(getattr(ctx, "billing", None), "_gateway_url", ""))

    # Compute price from live gateway catalog when reachable; fall back to editorial rate.
    catalog = await pp.load_topup_catalog(ctx) if has_live_gateway else None
    if catalog is not None:
        min_tok = catalog.min_tokens
        max_tok = catalog.max_tokens
        if tokens < min_tok or tokens > max_tok:
            return ActionResult.error(
                f"Amount must be between {min_tok:,} and {max_tok:,} credits."
            )
        price_cents = catalog.cents_for_tokens(tokens)
        prov = catalog.get_provider(req_provider) if req_provider else catalog.default_provider
        provider_id = prov.id if prov else (req_provider or catalog.default_provider_id or "stripe")
        off_session = bool(prov.capabilities.off_session) if prov else True
        if prov and prov.flow in ("redirect", "invoice", "manual"):
            off_session = False
    else:
        price_cents = ad.price_cents_for_tokens(tokens)
        provider_id = req_provider or "stripe"
        off_session = True

    try:
        if has_live_gateway:
            raw = await gw.create_topup_charge(
                ctx,
                tokens=tokens,
                price_cents=price_cents,
                provider=provider_id,
                off_session=off_session,
                save_payment_method=True,
            )
            succeeded = bool(raw.get("succeeded", False))
            requires_action = bool(raw.get("requires_action", False))
            pi_id = str(raw.get("payment_intent_id") or "")
            redirect_url = raw.get("redirect_url") or raw.get("checkout_url") or None
            provider_id = str(raw.get("provider") or provider_id)
        else:
            r = await ctx.billing.topup(tokens, price_cents, off_session=True)
            succeeded = bool(r.succeeded)
            requires_action = bool(r.requires_action)
            pi_id = str(r.payment_intent_id or "")
            redirect_url = None
    except httpx.HTTPStatusError as e:
        return ActionResult.error(_detail(e))      # 402 "Add a payment method first..." surfaces here
    except Exception as e:
        return ActionResult.error(f"Could not buy credits: {e}")

    data = TokenPurchaseOutcome(
        tokens=tokens,
        price_cents=price_cents,
        provider=provider_id,
        succeeded=succeeded,
        requires_action=requires_action,
        payment_intent_id=pi_id,
        redirect_url=redirect_url,
    )
    price_str = f"${price_cents / 100:,.2f}"
    card_ui = None
    if succeeded:
        summary = f"Added {tokens:,} credits ({price_str}) to your balance."
    elif redirect_url:
        summary = f"Continue payment for {tokens:,} credits ({price_str}) via {provider_id}: {redirect_url}"
        card_ui = ui.Card(
            title="Complete payment",
            subtitle=f"{tokens:,} credits - {price_str} via {provider_id.title()}",
            content=ui.Stack(direction="v", gap=2, children=[
                ui.Text("Click below to finish checkout with your selected payment provider."),
                ui.Button(
                    "Open payment page",
                    icon="ExternalLink",
                    variant="primary",
                    on_click=ui.Open(url=redirect_url),
                ),
            ]),
        )
    elif requires_action:
        summary = "Your bank needs to confirm this payment - open Billing to finish."
    else:
        summary = f"Top-up of {tokens:,} credits ({price_str}) initiated."
    return ActionResult.success(data=data, summary=summary, ui=card_ui)
