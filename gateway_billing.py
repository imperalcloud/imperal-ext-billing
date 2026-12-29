"""Billing · Single-source-of-truth HTTP client for imperal-auth-gateway.

Every billing figure (wallet split, local-day spend, unified ledger journal,
ledger summary breakdown, entry drill-down, CSV export, top-up config,
modular payment providers, pricing schema, and LLM usage) is read directly
from imperal-auth-gateway. No direct SQL guesses, no hardcoded prices.

Auth contract (gateway app/deps.py::get_user_or_service):
  - Service mode: X-Service-Token + X-Acting-User: <imperal_id>
  - JWT mode:     Authorization: Bearer <token>
"""
from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger("ext.billing.gateway")

_DEFAULT_GATEWAY_URL = "http://104.224.88.155:8085"

# Supported UI period slugs -> day span (None = all time)
PERIOD_SPANS: dict[str, int | None] = {
    "today": 1,
    "7d": 7,
    "30d": 30,
    "90d": 90,
    "all": None,
}


def _gateway_base(ctx: Any = None) -> str:
    billing = getattr(ctx, "billing", None)
    url = getattr(billing, "_gateway_url", "") if billing is not None else ""
    if not url:
        url = os.environ.get("IMPERAL_GATEWAY_URL", _DEFAULT_GATEWAY_URL)
    return url.rstrip("/")


def _user_id(ctx: Any = None) -> str:
    user = getattr(ctx, "user", None)
    if user is None:
        return ""
    return str(getattr(user, "imperal_id", "") or getattr(user, "id", "") or "")


def _auth_headers(ctx: Any = None, *, require_user: bool = True) -> dict[str, str]:
    """Build canonical auth headers matching imperal_sdk.billing.client."""
    billing = getattr(ctx, "billing", None)
    headers_fn = getattr(billing, "_headers", None)
    if callable(headers_fn):
        try:
            hdrs = dict(headers_fn())
            if hdrs:
                if require_user and "X-Service-Token" in hdrs and "X-Acting-User" not in hdrs:
                    uid = _user_id(ctx)
                    if uid:
                        hdrs["X-Acting-User"] = uid
                return hdrs
        except Exception:
            pass

    svc_token = os.environ.get("AUTH_SERVICE_TOKEN", "")
    headers: dict[str, str] = {}
    if svc_token:
        headers["X-Service-Token"] = svc_token
        uid = _user_id(ctx)
        if uid:
            headers["X-Acting-User"] = uid
    return headers


def period_to_date_range(
    period: str,
    tz_name: str = "UTC",
    *,
    now: datetime | None = None,
) -> tuple[str | None, str | None]:
    """Translate a period slug into (from_iso, to_iso) local dates for the gateway.

    Matches gateway app/billing/spend.py & ledger.py inclusive [from, to] semantics:
      - "today" -> (today, today)
      - "7d"    -> (today - 6d, today)
      - "30d"   -> (today - 29d, today)
      - "90d"   -> (today - 89d, today)
      - "all"   -> (None, None)
    """
    span = PERIOD_SPANS.get(period, 30)
    if span is None:
        return None, None
    try:
        zone: Any = ZoneInfo(tz_name or "UTC")
    except Exception:
        zone = timezone.utc
    now_utc = now or datetime.now(timezone.utc)
    today = now_utc.astimezone(zone).date()
    start = today - timedelta(days=span - 1)
    return start.isoformat(), today.isoformat()


def _qs(**params: Any) -> str:
    clean = {k: str(v) for k, v in params.items() if v is not None and v != ""}
    return ("?" + urlencode(clean)) if clean else ""


async def _get_json(
    ctx: Any,
    path: str,
    *,
    timeout: float = 8.0,
    require_user: bool = True,
) -> Any | None:
    """Best-effort GET returning parsed JSON, or None on any transport/HTTP failure."""
    headers = _auth_headers(ctx, require_user=require_user)
    if require_user and not headers:
        return None
    try:
        async with httpx.AsyncClient(base_url=_gateway_base(ctx), timeout=timeout) as client:
            resp = await client.get(path, headers=headers)
        if resp.status_code == 200:
            return resp.json()
        log.warning("gateway GET %s -> HTTP %s", path.split("?")[0], resp.status_code)
    except Exception as exc:
        log.warning("gateway GET %s failed: %s", path.split("?")[0], exc)
    return None


async def _get_text(
    ctx: Any,
    path: str,
    *,
    timeout: float = 15.0,
    require_user: bool = True,
) -> str | None:
    headers = _auth_headers(ctx, require_user=require_user)
    if require_user and not headers:
        return None
    try:
        async with httpx.AsyncClient(base_url=_gateway_base(ctx), timeout=timeout) as client:
            resp = await client.get(path, headers=headers)
        if resp.status_code == 200:
            return resp.text
        log.warning("gateway GET %s -> HTTP %s", path.split("?")[0], resp.status_code)
    except Exception as exc:
        log.warning("gateway GET %s failed: %s", path.split("?")[0], exc)
    return None


# ─── Public / User-Scoped Gateway Reads ───────────────────────────────── #


async def get_wallet_detail(ctx: Any) -> dict | None:
    """GET /v1/billing/wallet -> {balance, sub, purchased, plan, cap, included_tokens, ...}."""
    data = await _get_json(ctx, "/v1/billing/wallet")
    return data if isinstance(data, dict) else None


async def get_topup_config(ctx: Any) -> dict | None:
    """GET /v1/billing/topup-config -> {tiers, token_rate, custom_min_cents, custom_max_cents, providers, ...}."""
    data = await _get_json(ctx, "/v1/billing/topup-config", require_user=False)
    return data if isinstance(data, dict) else None


async def get_payment_providers(ctx: Any, *, capability: str | None = None) -> dict | None:
    """GET /v1/billing/payment-providers -> {providers: [...], default_provider: str}."""
    qs = _qs(capability=capability)
    data = await _get_json(ctx, f"/v1/billing/payment-providers{qs}", require_user=False)
    return data if isinstance(data, dict) else None


async def get_pricing_schema(ctx: Any) -> dict | None:
    """GET /v1/billing/pricing-schema -> canonical platform pricing schema."""
    data = await _get_json(ctx, "/v1/billing/pricing-schema", require_user=False)
    return data if isinstance(data, dict) else None


async def get_spend(
    ctx: Any,
    *,
    start: str | None = None,
    end: str | None = None,
) -> dict | None:
    """GET /v1/billing/spend -> {series: [{day, credits}], totals: {today, yesterday, month, all}, from, to, timezone}."""
    params: dict[str, Any] = {}
    if start:
        params["from"] = start
    if end:
        params["to"] = end
    qs = ("?" + urlencode(params)) if params else ""
    data = await _get_json(ctx, f"/v1/billing/spend{qs}")
    return data if isinstance(data, dict) and "totals" in data else None


async def get_ledger(
    ctx: Any,
    *,
    start: str | None = None,
    end: str | None = None,
    category: str | None = None,
    app_id: str | None = None,
    op: str | None = None,
    turn_id: str | None = None,
    cursor: str | None = None,
    limit: int = 50,
) -> dict | None:
    """GET /v1/billing/ledger -> {items: [...], next_cursor, page_size, timezone}."""
    params: dict[str, Any] = {"limit": max(1, min(int(limit), 200))}
    if start:
        params["from"] = start
    if end:
        params["to"] = end
    if category:
        params["category"] = category
    if app_id:
        params["app_id"] = app_id
    if op:
        params["op"] = op
    if turn_id:
        params["turn_id"] = turn_id
    if cursor:
        params["cursor"] = cursor
    qs = "?" + urlencode(params)
    data = await _get_json(ctx, f"/v1/billing/ledger{qs}")
    return data if isinstance(data, dict) and "items" in data else None


async def get_ledger_summary(
    ctx: Any,
    *,
    group_by: str = "category",
    start: str | None = None,
    end: str | None = None,
    category: str | None = None,
    app_id: str | None = None,
    op: str | None = None,
    turn_id: str | None = None,
) -> dict | None:
    """GET /v1/billing/ledger/summary -> {group_by, from, to, items, total, timezone}."""
    if group_by not in ("category", "app", "day", "turn"):
        group_by = "category"
    params: dict[str, Any] = {"group_by": group_by}
    if start:
        params["from"] = start
    if end:
        params["to"] = end
    if category:
        params["category"] = category
    if app_id:
        params["app_id"] = app_id
    if op:
        params["op"] = op
    if turn_id:
        params["turn_id"] = turn_id
    qs = "?" + urlencode(params)
    data = await _get_json(ctx, f"/v1/billing/ledger/summary{qs}")
    return data if isinstance(data, dict) and "items" in data else None


async def get_ledger_entry(ctx: Any, entry_id: int) -> dict | None:
    """GET /v1/billing/ledger/{entry_id} -> full entry + parent + refunds + calls + earnings."""
    data = await _get_json(ctx, f"/v1/billing/ledger/{int(entry_id)}")
    return data if isinstance(data, dict) and "id" in data else None


async def export_ledger_csv(
    ctx: Any,
    *,
    start: str | None = None,
    end: str | None = None,
    category: str | None = None,
    app_id: str | None = None,
    op: str | None = None,
    turn_id: str | None = None,
) -> str | None:
    """GET /v1/billing/ledger/export.csv -> CSV string from the canonical gateway ledger."""
    params: dict[str, Any] = {}
    if start:
        params["from"] = start
    if end:
        params["to"] = end
    if category:
        params["category"] = category
    if app_id:
        params["app_id"] = app_id
    if op:
        params["op"] = op
    if turn_id:
        params["turn_id"] = turn_id
    qs = ("?" + urlencode(params)) if params else ""
    return await _get_text(ctx, f"/v1/billing/ledger/export.csv{qs}")


# ─── Modular Payment Top-Up Write ─────────────────────────────────────── #


async def create_topup_charge(
    ctx: Any,
    *,
    tokens: int,
    price_cents: int,
    provider: str | None = None,
    off_session: bool = True,
    save_payment_method: bool = True,
    purchase_key: str | None = None,
) -> dict:
    """POST /v1/billing/topup through the gateway's modular payment provider router.

    Raises httpx.HTTPStatusError on 4xx/5xx so handlers surface the gateway's exact message.
    """
    payload: dict[str, Any] = {
        "tokens": int(tokens),
        "price_cents": int(price_cents),
        "save_payment_method": bool(save_payment_method),
        "off_session": bool(off_session),
        "purchase_key": purchase_key or f"ext_{uuid.uuid4().hex[:20]}",
    }
    if provider:
        payload["provider"] = provider.strip().lower()

    headers = _auth_headers(ctx, require_user=True)
    async with httpx.AsyncClient(base_url=_gateway_base(ctx), timeout=15.0) as client:
        resp = await client.post("/v1/billing/topup", json=payload, headers=headers)
        resp.raise_for_status()
        return resp.json()
