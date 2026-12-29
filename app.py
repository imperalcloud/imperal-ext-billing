"""Billing · Shared state, extension setup, and data helpers."""
from __future__ import annotations

import json
import logging
import os

import redis.asyncio as aioredis

from imperal_sdk import Extension
from imperal_sdk.chat import ChatExtension, ActionResult

log = logging.getLogger("billing")


# ─── Extension ────────────────────────────────────────────────────────── #

ext = Extension("billing", version="2.11.0", capabilities=["billing:read", "billing:write"],
    system=True,  # Imperal-owned platform app (mirrors admin/marketplace) —
    # first-party, hidden from Marketplace search, auto-installed for every
    # user. Was missing here (same latent gap found+fixed on developer-ext,
    # 2026-07-16) even though developer_apps.system was hand-seeded to 1 in
    # the DB; deploy_app now self-heals `system` FROM this manifest field on
    # every deploy, so without this declaration the next billing deploy
    # would have silently flipped the DB flag back to 0.
    display_name='Billing',
    description=(
        'Billing dashboard - buy credits with modular payment providers, review canonical ledger and activity log, inspect real spend analytics and breakdowns, manage subscription plan, and export usage reports.'
    ),
    icon="icon.svg",
    actions_explicit=True,
)

chat = ChatExtension(
    ext,
    "tool_billing_chat",
    description=(
        "Billing assistant - check credit balance, buy credits, inspect canonical ledger and spending breakdown, "
        "list payment providers, manage subscription plans, and export transactions. All actions cost 0 credits."
    ),
    system_prompt=(
        "Billing module - the user's account, subscription, saved cards, modular payment providers, "
        "credit balance, canonical ledger, payment history, and spending analytics.\n\n"
        "You can show the user's plan, balance, saved cards, available payment providers, canonical ledger, "
        "spending breakdown, and payment history; buy credits (preset or custom amount via any enabled provider); "
        "upgrade or downgrade their plan; and remove a saved card or set a different card as the default.\n\n"
        "Money and destructive actions (buy_tokens, upgrade_plan, downgrade_plan, "
        "set_default_payment_method, remove_payment_method) require the user to "
        "confirm - the system handles the confirmation prompt automatically, so "
        "do not invent your own confirmation step.\n\n"
        "Read tools (no confirmation): get_balance, get_plan, list_payment_providers, "
        "list_payment_methods, list_payments, get_ledger, get_ledger_summary, "
        "spending_report, topup_status, export_csv.\n\n"
        "SEVERAL CARDS AT ONCE: when the user names more than one card in a "
        "single breath (\"remove the two old visas\", \"delete 4242 and 5555\"), "
        "call bulk_remove_payment_methods ONCE with every card in pm_ids - "
        "never loop remove_payment_method, which fires one confirmation per "
        "card. Entries may be a pm_id, the last four digits, or \"visa 4242\"; "
        "an ambiguous term is reported with its candidates rather than "
        "guessed. Partial success is reported per card: lead with the cards "
        "that WERE removed, then name the ones the server refused.\n\n"
        "Adding a new card is done in the billing panel."
    ),
)


# ─── Health Check ─────────────────────────────────────────────────────── #

@ext.health_check
async def health(ctx) -> dict:
    return {"status": "ok", "version": ext.version}


@ext.on_install
async def on_install(ctx):
    uid = ctx.user.imperal_id if ctx and hasattr(ctx, "user") and ctx.user else "system"
    log.info(f"billing installed for user {uid}")


# ─── Context Helpers ──────────────────────────────────────────────────── #

def _user_id(ctx) -> str:
    return ctx.user.imperal_id if hasattr(ctx, "user") and ctx.user else ""


# ─── Redis Client ─────────────────────────────────────────────────────── #

_redis: aioredis.Redis | None = None


def _get_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.Redis(
            host=os.getenv("REDIS_HOST", "104.224.88.155"),
            port=int(os.getenv("REDIS_PORT", "6379")),
            password=os.getenv("REDIS_PASS"),
            db=0, decode_responses=True,
        )
    return _redis


# ─── Wallet Data (Redis) ─────────────────────────────────────────────── #

PLAN_FEATURES = {
    "micro":      {"tokens": 500,     "extensions": 2,    "models": ["economy"]},
    "starter":    {"tokens": 15_000,  "extensions": 5,    "models": ["economy", "standard"]},
    "pro":        {"tokens": 50_000,  "extensions": 10,   "models": ["economy", "standard", "premium"]},
    "business":   {"tokens": 200_000, "extensions": 25,   "models": ["economy", "standard", "premium"]},
    "enterprise": {"tokens": None,    "extensions": None, "models": ["economy", "standard", "premium"]},
}


async def get_wallet(ctx) -> dict:
    """Get balance, plan, cap from Redis + SDK."""
    try:
        info = await ctx.billing.get_balance()
        balance, plan, cap = info.balance, info.plan, info.cap
    except Exception:
        balance, plan, cap = 0, "unknown", 0
    pct = round(balance / cap * 100) if cap > 0 else 0
    features = PLAN_FEATURES.get(plan, PLAN_FEATURES["micro"])
    return {
        "balance": balance, "plan": plan, "cap": cap,
        "pct": pct, "features": features,
    }


async def get_pricing_config() -> dict:
    """Live extension pricing (the kernel resolver's own source) + platform fee per tier.

    Source of truth = the per-extension hashes ``imperal:billing:pricing:{app_id}``
    written by the gateway on deploy (``mode`` + a per-function price map) and read by
    the kernel for every billed action. We surface the REAL data: the per-function
    base prices and the platform fee per model tier (Imperal's LLM-resale markup) —
    NOT the legacy ``price_read/write/destructive`` fields, which nothing writes
    anymore (they used to render a meaningless hardcoded 1/5/10 fallback).
    """
    r = _get_redis()
    ext_keys = await r.keys("imperal:billing:pricing:*")
    extensions = []
    for key in sorted(ext_keys):
        app_id = key.split(":")[-1]
        data = await r.hgetall(key)
        mode = data.get("mode", "category")

        functions: dict[str, int] = {}
        raw_fn = data.get("functions")
        if raw_fn:
            try:
                functions = {str(k): int(v) for k, v in json.loads(raw_fn).items()}
            except (json.JSONDecodeError, TypeError, ValueError, AttributeError):
                functions = {}

        prices = sorted(functions.values())
        if mode == "free":
            price_range = "free"
        elif prices:
            lo, hi = prices[0], prices[-1]
            price_range = str(lo) if lo == hi else f"{lo}–{hi}"
        else:
            # per_function with no map → kernel falls back to CATEGORY_DEFAULTS (1/5/10)
            price_range = "default 1/5/10"

        extensions.append({
            "app_id": app_id,
            "mode": mode,
            "functions": functions,
            "fn_count": len(functions),
            "price_range": price_range,
        })

    # Real display names from the canonical source (developer_apps — same as marketplace);
    # fall back to a humanized app_id for system apps not in the table.
    try:
        import queries
        names = await queries.get_app_display_names()
    except Exception:
        names = {}
    for e in extensions:
        e["name"] = names.get(e["app_id"]) or e["app_id"].replace("-", " ").replace("_", " ").title()

    platform_fees = await get_platform_fees()
    return {"extensions": extensions, "platform_fees": platform_fees}


async def gateway_get(path: str, timeout: float = 5.0):
    """GET one of the gateway's doors as this extension's service; the parsed JSON, or None on any miss.
    The one way this extension reads the gateway (platform fees, metered usage, model calls)."""
    try:
        import httpx
        gw = os.environ.get("IMPERAL_GATEWAY_URL", "http://104.224.88.155:8085")
        async with httpx.AsyncClient(base_url=gw, timeout=timeout) as c:
            resp = await c.get(path, headers={"X-Service-Token": os.environ.get("AUTH_SERVICE_TOKEN", "")})
        if resp.status_code == 200:
            return resp.json()
        log.warning("gateway %s: HTTP %s", path.split("?")[0], resp.status_code)
    except Exception as e:
        log.warning("gateway %s failed: %s", path.split("?")[0], e)
    return None


async def get_platform_fees() -> dict:
    """Per-tier platform fee (Imperal's LLM-resale markup), live from the gateway
    ``/v1/internal/billing/platform-fees`` (unified_config = single source of truth,
    same endpoint the kernel reads). Falls back to the kernel defaults on any miss."""
    fallback = {"economy": 60, "standard": 250, "premium": 2200}
    try:
        import httpx
        gw = os.environ.get("IMPERAL_GATEWAY_URL", "http://104.224.88.155:8085")
        token = os.environ.get("AUTH_SERVICE_TOKEN", "")
        async with httpx.AsyncClient(base_url=gw, timeout=5) as c:
            resp = await c.get("/v1/internal/billing/platform-fees",
                               headers={"X-Service-Token": token})
            if resp.status_code == 200:
                data = resp.json() or {}
                fees = {t: int(data[t]) for t in ("economy", "standard", "premium")
                        if isinstance(data.get(t), (int, float))}
                if fees:
                    return {**fallback, **fees}
    except Exception:
        pass
    return fallback


async def get_user_usage(user_id: str) -> dict:
    """Full metered usage for one user, live from the gateway
    ``/v1/billing/internal/user-usage/{user_id}``.

    Why not ``ctx.billing.check_limits()``: for a service token the SDK
    resolves check_limits() to ``/internal/user-limits/{uid}``, which returns
    ``{plan, limits}`` only -- no usage at all. That endpoint sits on the
    kernel's per-turn hot path, so it is deliberately kept tiny and must NOT
    be widened with per-tool usage (the heaviest live account carries ~22 KB
    of it). The gateway therefore exposes usage on its own on-demand endpoint,
    and this is the caller.

    Returns ``{plan, limits, usage, exceeded}``; ``{}`` on any failure so a
    reporting read can degrade instead of erroring.
    """
    try:
        import httpx
        gw = os.environ.get("IMPERAL_GATEWAY_URL", "http://104.224.88.155:8085")
        token = os.environ.get("AUTH_SERVICE_TOKEN", "")
        async with httpx.AsyncClient(base_url=gw, timeout=5) as c:
            resp = await c.get(f"/v1/billing/internal/user-usage/{user_id}",
                               headers={"X-Service-Token": token})
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict):
                    return data
    except Exception as e:
        log.warning("user usage fetch failed for %s: %s", user_id, e)
    return {}


# ─── Timezone Helper ──────────────────────────────────────────────────── #

from formatters import (  # noqa: F401
    format_time, format_time_full, humanize_tool, humanize_reason, get_user_timezone,
)
