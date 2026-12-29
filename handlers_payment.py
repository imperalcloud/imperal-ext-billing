"""Billing · Payment-related chat functions."""
from __future__ import annotations

from pydantic import BaseModel, Field

from app import chat, ActionResult, _user_id
from models import TopupRecord, TopupStatusResponse
from models_account import (
    PaymentMethodList,
    PaymentHistory,
    PaymentProviderList,
    LedgerPageEntity,
    LedgerSummaryEntity,
)


class EmptyParams(BaseModel):
    pass


class LedgerQueryParams(BaseModel):
    period: str = Field(default="30d", description="Time period: today, 7d, 30d, 90d, all.")
    category: str = Field(default="", description="Optional category filter (e.g. model, apps, topups, refunds).")
    app_id: str = Field(default="", description="Optional extension app_id filter.")
    op: str = Field(default="", description="Optional ledger op filter (charge, credit, refund, burn, clawback).")
    cursor: str = Field(default="", description="Optional keyset cursor from a previous page.")
    limit: int = Field(default=50, ge=1, le=200, description="Page size (1..200).")


class LedgerSummaryParams(BaseModel):
    period: str = Field(default="30d", description="Time period: today, 7d, 30d, 90d, all.")
    group_by: str = Field(default="category", description="Breakdown dimension: category, app, day, or turn.")
    category: str = Field(default="", description="Optional category filter.")
    app_id: str = Field(default="", description="Optional extension app_id filter.")


@chat.function(
    "topup_status",
    action_type="read",
    description="Check status of recent top-up payments.",
    data_model=TopupStatusResponse,
)
async def fn_topup_status(ctx, params: EmptyParams) -> ActionResult:
    try:
        import queries
        uid = _user_id(ctx)
        result = await queries.get_transaction_history(
            uid, limit=5, period="30d", tx_type="credit",
        )
        credits = [t for t in result["transactions"] if t.get("reason") == "topup"]
        if not credits:
            return ActionResult.success(
                data=TopupStatusResponse(items=[], total=0),
                summary="No recent top-up payments found.",
            )

        lines = []
        for c in credits:
            lines.append(f"  +{c['amount']:,} tok — {c['created_at'][:10]}")

        return ActionResult.success(
            data=TopupStatusResponse(
                items=[TopupRecord(**c) for c in credits],
                total=len(credits),
            ),
            summary=f"Recent top-ups:\n" + "\n".join(lines),
        )
    except Exception as e:
        return ActionResult.error(f"Failed: {e}")


@chat.function(
    "list_payment_methods",
    action_type="read",
    description="List the user's saved payment methods (credit/debit cards): brand, last 4 digits, expiry, and which is the default.",
    data_model=PaymentMethodList,
)
async def fn_list_payment_methods(ctx, params: EmptyParams) -> ActionResult:
    cards = await ctx.billing.list_payment_methods()  # list[PaymentMethod]; safe-degrades to []
    items = [{
        "id": c.id, "brand": c.brand, "last4": c.last4,
        "exp_month": c.exp_month, "exp_year": c.exp_year,
        "is_default": c.is_default, "type": c.type,
    } for c in cards]
    default = next((c for c in cards if c.is_default), None)
    summary = (
        f"{len(items)} saved card(s)."
        + (f" Default: {default.brand.title()} ····{default.last4}." if default else "")
    ) if items else "No saved cards yet."
    return ActionResult.success(
        data=PaymentMethodList(items=items, total=len(items)), summary=summary,
    )


@chat.function(
    "list_payments",
    action_type="read",
    description="List the user's payment history (subscriptions and token top-ups): amount, date, status, and a receipt link where available.",
    data_model=PaymentHistory,
)
async def fn_list_payments(ctx, params: EmptyParams) -> ActionResult:
    pays = await ctx.billing.list_payments(limit=50, offset=0)  # list[PaymentRecord]; safe-degrades to []
    items = [{
        "payment_intent_id": p.payment_intent_id, "amount_cents": p.amount_cents,
        "currency": p.currency, "tokens": p.tokens, "status": p.status, "type": p.type,
        "created_at": p.created_at, "completed_at": p.completed_at, "receipt_url": p.receipt_url,
    } for p in pays]
    summary = f"{len(items)} payment(s) on file." if items else "No payments yet."
    return ActionResult.success(
        data=PaymentHistory(items=items, total=len(items), has_more=len(items) >= 50),
        summary=summary,
    )


@chat.function(
    "list_payment_providers",
    action_type="read",
    description="List all enabled modular payment providers available for credit top-ups (cards, wallets, crypto, etc.) and their capabilities.",
    data_model=PaymentProviderList,
)
async def fn_list_payment_providers(ctx, params: EmptyParams) -> ActionResult:
    import payment_providers as pp

    catalog = await pp.load_topup_catalog(ctx)
    items = [
        {
            "id": p.id,
            "label": p.label,
            "kind": p.kind,
            "flow": p.flow,
            "is_default": p.id == catalog.default_provider_id or p.is_default,
            "capabilities": {
                "topup": p.capabilities.topup,
                "subscriptions": p.capabilities.subscriptions,
                "saved_methods": p.capabilities.saved_methods,
                "off_session": p.capabilities.off_session,
                "auto_topup": p.capabilities.auto_topup,
                "billing_portal": p.capabilities.billing_portal,
                "currencies": list(p.capabilities.currencies),
            },
        }
        for p in catalog.providers
    ]
    summary = (
        f"{len(items)} payment provider(s) available: "
        + ", ".join(p["label"] for p in items)
        + f" (default: {catalog.default_provider_id or 'none'})."
        if items
        else "No payment providers are currently advertised by the gateway."
    )
    return ActionResult.success(
        data=PaymentProviderList(
            items=items,
            total=len(items),
            default_provider=catalog.default_provider_id or None,
        ),
        summary=summary,
    )


@chat.function(
    "get_ledger",
    action_type="read",
    description="Read the user's canonical credit ledger (activity log) from the gateway with optional period, category, app, and op filters.",
    data_model=LedgerPageEntity,
)
async def fn_get_ledger(ctx, params: LedgerQueryParams) -> ActionResult:
    import gateway_billing as gw

    start, end = gw.period_to_date_range(params.period)
    page = await gw.get_ledger(
        ctx,
        start=start,
        end=end,
        category=params.category or None,
        app_id=params.app_id or None,
        op=params.op or None,
        cursor=params.cursor or None,
        limit=params.limit,
    )
    if page is None:
        return ActionResult.error("Ledger is temporarily unavailable from the billing gateway.")
    items = page.get("items") or []
    return ActionResult.success(
        data=LedgerPageEntity(
            items=items,
            total=len(items),
            next_cursor=page.get("next_cursor"),
            timezone=page.get("timezone"),
        ),
        summary=f"Loaded {len(items)} ledger entries ({params.period}).",
    )


@chat.function(
    "get_ledger_summary",
    action_type="read",
    description="Get the canonical spending and credit breakdown from the gateway ledger, grouped by category, app, day, or turn.",
    data_model=LedgerSummaryEntity,
)
async def fn_get_ledger_summary(ctx, params: LedgerSummaryParams) -> ActionResult:
    import gateway_billing as gw

    group_by = params.group_by if params.group_by in ("category", "app", "day", "turn") else "category"
    start, end = gw.period_to_date_range(params.period)
    res = await gw.get_ledger_summary(
        ctx,
        start=start,
        end=end,
        group_by=group_by,
        category=params.category or None,
        app_id=params.app_id or None,
    )
    if res is None:
        return ActionResult.error("Ledger summary is temporarily unavailable from the billing gateway.")
    items = res.get("items") or []
    total = res.get("total") or {}
    return ActionResult.success(
        data=LedgerSummaryEntity(
            items=items,
            total=len(items),
            group_by=res.get("group_by") or group_by,
            total_amount=int(total.get("amount") or 0),
            total_rows=int(total.get("rows") or 0),
            timezone=res.get("timezone"),
        ),
        summary=(
            f"Breakdown by {group_by} ({params.period}): "
            f"{len(items)} bucket(s), net {int(total.get('amount') or 0):+,} credits "
            f"across {int(total.get('rows') or 0):,} ledger rows."
        ),
    )
