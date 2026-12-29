"""Account/billing data helpers for Layer 2d panels + handlers.

Pure, side-effect-light functions: token pricing, degraded-sentinel detection,
billing-profile read, plan catalog and live pricing-schema fetch from the gateway."""
import os
import logging

log = logging.getLogger("ext.billing.account_data")

DEFAULT_CREDITS_PER_USD = 1000
_PROFILE_KEYS = ("name", "company", "vat", "country")
_NON_SELF_SERVICE = ("free", "unknown", "enterprise")


def price_cents_for_tokens(tokens: int, credits_per_usd: int = DEFAULT_CREDITS_PER_USD) -> int:
    """Editorial top-up price preview based on gateway credits_per_dollar.
    The gateway recomputes server-side on the actual charge - this is only for UI display."""
    rate = max(1, int(credits_per_usd or DEFAULT_CREDITS_PER_USD))
    return int(round((int(tokens) / rate) * 100))


def parse_credit_amount(raw, token_rate: int = DEFAULT_CREDITS_PER_USD) -> tuple[int | None, str | None]:
    """Parse a user-typed credit or USD amount into integer credits.

    Accepts:
      - USD amounts: "$100", "$250", "$12.50", "150$", "250 usd"
      - Shorthand credits: "15k", "150K", "1.5M"
      - Whole credits: "15000", "150,000", "250 000", "50000 credits"
    Returns (None, None) when raw is empty; (None, error_msg) when invalid.
    """
    text = str(raw if raw is not None else "").strip()
    if not text:
        return None, None

    rate = max(1, int(token_rate or DEFAULT_CREDITS_PER_USD))
    low = text.lower().strip()
    is_usd = low.startswith("$") or low.endswith("$") or low.endswith("usd")
    if is_usd:
        num_str = low.replace("$", "").replace("usd", "").replace(",", "").replace("_", "").replace(" ", "")
        try:
            dollars = float(num_str)
        except ValueError:
            return None, f"Invalid USD amount: '{text}'. Enter e.g. $100, $250, or $12.50."
        if dollars <= 0:
            return None, "Amount must be greater than zero."
        tokens = int(round(dollars * rate))
        if tokens <= 0:
            return None, "Amount must be greater than zero."
        return tokens, None

    for suffix in ("credits", "credit", "tokens", "token", "tok"):
        if low.endswith(suffix):
            low = low[:-len(suffix)].strip()
            break
    cleaned = low.replace(",", "").replace("_", "").replace(" ", "")
    mult = 1
    if cleaned.endswith("k"):
        mult = 1_000
        cleaned = cleaned[:-1]
    elif cleaned.endswith("m"):
        mult = 1_000_000
        cleaned = cleaned[:-1]

    if mult > 1:
        try:
            val = float(cleaned)
        except ValueError:
            return None, f"Invalid credit amount: '{text}'. Enter credits (e.g. 150000 or 150k) or USD (e.g. $150)."
        if val <= 0:
            return None, "Credit amount must be greater than zero."
        return int(round(val * mult)), None

    if cleaned.isdigit():
        val_int = int(cleaned)
        if val_int <= 0:
            return None, "Credit amount must be greater than zero."
        return val_int, None

    return None, f"Invalid credit amount: '{text}'. Enter credits (e.g. 150000 or 150k) or USD (e.g. $150)."


def format_usd_for_tokens(tokens: int, credits_per_usd: int = DEFAULT_CREDITS_PER_USD) -> str:
    """Format token pack USD price cleanly ($5, $10, or $12.50)."""
    cents = price_cents_for_tokens(tokens, credits_per_usd)
    if cents % 100 == 0:
        return f"${cents // 100:,}"
    return f"${cents / 100:,.2f}"


def is_self_service_plan(plan: dict) -> bool:
    """True when a gateway catalog plan is public and chargeable self-serve."""
    if not isinstance(plan, dict):
        return False
    name = (plan.get("name") or "").strip().lower()
    if not name or name in _NON_SELF_SERVICE:
        return False
    if plan.get("is_public") is False or plan.get("is_active") is False:
        return False
    try:
        return float(plan.get("price") or 0) > 0
    except (TypeError, ValueError):
        return False


def plan_display_name(plan: dict | str) -> str:
    """Human label for a plan from gateway catalog (display_name preferred over slug)."""
    if isinstance(plan, dict):
        dn = (plan.get("display_name") or "").strip()
        if dn:
            return dn
        slug = (plan.get("name") or "").strip()
    else:
        slug = str(plan or "").strip()
    low = slug.lower()
    if low.startswith("vault_") and low.endswith("gb"):
        size = low[len("vault_"):-len("gb")]
        return f"Vault {size.upper()} GB"
    return slug.replace("_", " ").title() if slug else "Free"


def balance_unavailable(balance) -> bool:
    """True when get_balance() returned its safe-degraded sentinel."""
    return getattr(balance, "balance", 0) == 0 and getattr(balance, "plan", "") == "unknown"


def subscription_unavailable(sub) -> bool:
    """True when get_subscription() returned its safe-degraded sentinel."""
    return getattr(sub, "status", "") == "unavailable" or getattr(sub, "plan", "") == "unknown"


def read_billing_profile(ctx) -> dict:
    """Read the billing/VAT profile from ctx.user.attributes.billing (read-only in Phase 1)."""
    attrs = getattr(ctx.user, "attributes", None) or {}
    billing = attrs.get("billing") if isinstance(attrs, dict) else {}
    billing = billing or {}
    return {k: (billing.get(k) or "") for k in _PROFILE_KEYS}


async def fetch_plan_catalog(ctx) -> list[dict]:
    """Fetch the public plan catalog from the gateway. Returns [] on any failure
    (panel shows current plan only). Source: GET {GATEWAY}/v1/billing/plans."""
    import httpx
    base = os.getenv("IMPERAL_GATEWAY_URL", "https://auth.imperal.io").rstrip("/")
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{base}/v1/billing/plans", timeout=10)
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else data.get("plans", [])
    except Exception as e:
        log.warning("plan catalog fetch failed: %s", e)
        return []


async def fetch_pricing_schema(ctx) -> dict:
    """Fetch the live public pricing schema from GET {GATEWAY}/v1/billing/pricing-schema."""
    import httpx
    base = os.getenv("IMPERAL_GATEWAY_URL", "https://auth.imperal.io").rstrip("/")
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{base}/v1/billing/pricing-schema", timeout=10)
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else {}
    except Exception as e:
        log.warning("pricing schema fetch failed: %s", e)
        return {}
