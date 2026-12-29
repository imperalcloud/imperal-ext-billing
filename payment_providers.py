"""Billing · Modular payment provider registry & top-up catalog layer.

Design invariants (zero vendor hardcode):
  - Providers, capabilities, flows, token rate, and preset tiers come live
    from imperal-auth-gateway (/v1/billing/topup-config and /v1/billing/payment-providers).
  - Adding PayPal, Cryptomus, or any future payment rail on the gateway
    automatically surfaces it in Billing UI and handlers with zero UI rewrite.
  - Execution behavior is decided strictly by provider `flow` and `capabilities`,
    never by checking vendor names.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import gateway_billing as gw

# Editorial display fallback used ONLY when gateway /topup-config is unreachable
# (flagged via catalog.live == False; gateway always computes authoritative charge).
_FALLBACK_TOKEN_RATE = 1000
_FALLBACK_MIN_CENTS = 100
_FALLBACK_MAX_CENTS = 100_000
_FALLBACK_PRESET_CENTS = (500, 1000, 2000, 5000, 10000, 25000)


@dataclass(frozen=True)
class ProviderCapabilities:
    """Feature matrix advertised by the gateway for a payment provider."""

    topup: bool = True
    subscriptions: bool = False
    saved_methods: bool = False
    off_session: bool = False
    auto_topup: bool = False
    setup_intent: bool = False
    billing_portal: bool = False
    refunds: bool = False
    currencies: tuple[str, ...] = ("usd",)

    def supports(self, cap: str) -> bool:
        val = getattr(self, (cap or "").strip().lower(), None)
        return bool(val) if isinstance(val, bool) else False


@dataclass(frozen=True)
class ProviderInfo:
    """Normalized descriptor of one payment provider from the gateway."""

    id: str
    label: str
    kind: str = "card"
    flow: str = "embedded_elements"
    enabled: bool = True
    is_default: bool = False
    capabilities: ProviderCapabilities = field(default_factory=ProviderCapabilities)
    client_config: dict[str, Any] = field(default_factory=dict)

    @property
    def kind_label(self) -> str:
        return {
            "card": "Card",
            "wallet": "Digital Wallet",
            "crypto": "Crypto",
            "bank": "Bank Transfer",
        }.get((self.kind or "").lower(), (self.kind or "Payment").title())

    @property
    def icon(self) -> str:
        return {
            "card": "CreditCard",
            "wallet": "Wallet",
            "crypto": "Coins",
            "bank": "Landmark",
        }.get((self.kind or "").lower(), "CreditCard")

    @property
    def icon_name(self) -> str:
        return self.icon


@dataclass(frozen=True)
class TopUpTier:
    """One selectable credit package."""

    tokens: int
    price_cents: int
    label: str
    popular: bool = False

    @property
    def tokens_short(self) -> str:
        if self.tokens >= 1_000_000:
            val = f"{self.tokens / 1_000_000:.1f}".rstrip("0").rstrip(".")
            return f"{val}M"
        if self.tokens >= 1_000:
            val = f"{self.tokens / 1_000:.1f}".rstrip("0").rstrip(".")
            return f"{val}K"
        return str(self.tokens)


@dataclass(frozen=True)
class TopUpCatalog:
    """Live top-up pricing, presets, bounds, and eligible modular payment providers."""

    token_rate: int
    tiers: tuple[TopUpTier, ...]
    custom_min_cents: int
    custom_max_cents: int
    providers: tuple[ProviderInfo, ...]
    default_provider_id: str
    live: bool = True

    @property
    def min_tokens(self) -> int:
        return max(1, int(round((self.custom_min_cents / 100.0) * self.token_rate)))

    @property
    def max_tokens(self) -> int:
        return max(self.min_tokens, int(round((self.custom_max_cents / 100.0) * self.token_rate)))

    @property
    def custom_min_tokens(self) -> int:
        return self.min_tokens

    @property
    def custom_max_tokens(self) -> int:
        return self.max_tokens

    def cents_for_tokens(self, tokens: int) -> int:
        """Compute authoritative display price in cents for a credit count at the live token_rate."""
        return compute_price_cents(tokens, self.token_rate)

    def get_provider(self, provider_id: str | None) -> ProviderInfo | None:
        if not provider_id:
            return self.default_provider
        pid = provider_id.strip().lower()
        for p in self.providers:
            if p.id == pid:
                return p
        return self.default_provider

    def provider_by_id(self, provider_id: str | None) -> ProviderInfo | None:
        return self.get_provider(provider_id)

    @property
    def default_provider(self) -> ProviderInfo | None:
        for p in self.providers:
            if p.id == self.default_provider_id:
                return p
        return self.providers[0] if self.providers else None


def parse_provider(raw: dict[str, Any]) -> ProviderInfo:
    """Parse one gateway PaymentProviderDescriptor dict into ProviderInfo."""
    caps_raw = raw.get("capabilities") if isinstance(raw.get("capabilities"), dict) else {}
    currencies = caps_raw.get("currencies")
    curr_tuple = tuple(str(c).lower() for c in currencies) if isinstance(currencies, (list, tuple)) and currencies else ("usd",)
    caps = ProviderCapabilities(
        topup=bool(caps_raw.get("topup", True)),
        subscriptions=bool(caps_raw.get("subscriptions", False)),
        saved_methods=bool(caps_raw.get("saved_methods", False)),
        off_session=bool(caps_raw.get("off_session", False)),
        auto_topup=bool(caps_raw.get("auto_topup", False)),
        setup_intent=bool(caps_raw.get("setup_intent", False)),
        billing_portal=bool(caps_raw.get("billing_portal", False)),
        refunds=bool(caps_raw.get("refunds", False)),
        currencies=curr_tuple,
    )
    return ProviderInfo(
        id=str(raw.get("id") or "").strip().lower(),
        label=str(raw.get("label") or raw.get("id") or "Payment").strip(),
        kind=str(raw.get("kind") or "card").strip().lower(),
        flow=str(raw.get("flow") or "embedded_elements").strip().lower(),
        enabled=bool(raw.get("enabled", True)),
        is_default=bool(raw.get("is_default", False)),
        capabilities=caps,
        client_config=dict(raw.get("client_config") or {}),
    )


def format_price(cents: int, currency: str = "usd") -> str:
    """Format cents into a crisp human price ($5, $12.50, $100)."""
    dollars = int(cents) / 100.0
    sym = "$" if (currency or "usd").lower() == "usd" else f"{currency.upper()} "
    if int(cents) % 100 == 0:
        return f"{sym}{int(dollars):,}"
    return f"{sym}{dollars:,.2f}"


def compute_price_cents(tokens: int, token_rate: int = _FALLBACK_TOKEN_RATE) -> int:
    """Compute display price in cents from tokens and live token_rate (tokens per $1)."""
    rate = max(1, int(token_rate or _FALLBACK_TOKEN_RATE))
    return max(1, int(round((int(tokens) / rate) * 100)))


def _build_tiers(raw_tiers: list[dict[str, Any]] | None, token_rate: int) -> tuple[TopUpTier, ...]:
    tiers: list[TopUpTier] = []
    if isinstance(raw_tiers, list) and raw_tiers:
        for t in raw_tiers:
            try:
                tok = int(t["tokens"])
                cents = int(t["price_cents"])
                lbl = str(t.get("label") or format_price(cents))
                if tok > 0 and cents > 0:
                    tiers.append(TopUpTier(tokens=tok, price_cents=cents, label=lbl))
            except (KeyError, TypeError, ValueError):
                continue

    if not tiers:
        for cents in _FALLBACK_PRESET_CENTS:
            tok = int(round((cents / 100.0) * token_rate))
            tiers.append(TopUpTier(tokens=tok, price_cents=cents, label=format_price(cents)))

    # Mark the middle/second package as popular if we have >= 3 tiers
    if len(tiers) >= 3:
        pop_idx = 1 if len(tiers) <= 4 else 2
        tiers[pop_idx] = TopUpTier(
            tokens=tiers[pop_idx].tokens,
            price_cents=tiers[pop_idx].price_cents,
            label=tiers[pop_idx].label,
            popular=True,
        )
    return tuple(tiers)


async def load_topup_catalog(ctx: Any) -> TopUpCatalog:
    """Load live top-up tiers, token rate, and enabled payment providers from the gateway."""
    cfg = await gw.get_topup_config(ctx)
    live = cfg is not None

    token_rate = int((cfg or {}).get("token_rate") or _FALLBACK_TOKEN_RATE)
    if token_rate <= 0:
        token_rate = _FALLBACK_TOKEN_RATE
    min_cents = int((cfg or {}).get("custom_min_cents") or _FALLBACK_MIN_CENTS)
    max_cents = int((cfg or {}).get("custom_max_cents") or _FALLBACK_MAX_CENTS)

    raw_providers = (cfg or {}).get("providers")
    default_provider_id = ""
    if not isinstance(raw_providers, list) or not raw_providers:
        prov_resp = await gw.get_payment_providers(ctx, capability="topup")
        if isinstance(prov_resp, dict):
            raw_providers = prov_resp.get("providers") or []
            default_provider_id = str(prov_resp.get("default_provider") or "").strip().lower()

    parsed: list[ProviderInfo] = []
    for raw in (raw_providers or []):
        if isinstance(raw, dict):
            p = parse_provider(raw)
            if p.id and p.enabled and p.capabilities.supports("topup"):
                parsed.append(p)

    if not default_provider_id:
        default_provider_id = next((p.id for p in parsed if p.is_default), parsed[0].id if parsed else "")

    tiers = _build_tiers((cfg or {}).get("tiers"), token_rate)
    return TopUpCatalog(
        token_rate=token_rate,
        tiers=tiers,
        custom_min_cents=min_cents,
        custom_max_cents=max_cents,
        providers=tuple(parsed),
        default_provider_id=default_provider_id,
        live=live,
    )


def resolve_topup_mode(provider: ProviderInfo | None, *, has_saved_method: bool) -> str:
    """Decide how a payment executes strictly from provider capabilities & flow.

    Returns one of:
      - "off_session": instant 1-click charge on saved method (with confirmation prompt)
      - "modal_checkout": interactive checkout flow (card input / embedded elements)
      - "redirect": external provider checkout/invoice redirect (e.g. PayPal, Cryptomus)
      - "manual": invoice / manual settlement
    """
    if provider is None:
        return "off_session" if has_saved_method else "modal_checkout"
    if provider.flow == "manual":
        return "manual"
    if provider.flow in ("redirect", "invoice"):
        return "redirect"
    if provider.capabilities.off_session and has_saved_method:
        return "off_session"
    return "modal_checkout"
