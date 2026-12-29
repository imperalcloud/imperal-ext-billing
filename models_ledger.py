"""SDL return entities for canonical gateway ledger & modular payment providers."""
from typing import Optional
from pydantic import model_validator
from imperal_sdk import sdl


class PaymentProviderEntity(sdl.Entity):
    """One enabled modular payment provider advertised by the gateway."""
    label: Optional[str] = None
    kind: Optional[str] = None
    flow: Optional[str] = None
    is_default: Optional[bool] = None
    capabilities: Optional[dict] = None

    @model_validator(mode="before")
    @classmethod
    def _sdl_canon(cls, data):
        if isinstance(data, dict):
            data.setdefault("id", data.get("id") or "")
            data.setdefault("title", data.get("label") or (data.get("id") or "").title())
        return data


class PaymentProviderList(sdl.EntityList[PaymentProviderEntity]):
    """sdl.EntityList of available payment providers."""
    default_provider: Optional[str] = None


class LedgerEntryEntity(sdl.Entity):
    """One row from the canonical gateway /v1/billing/ledger."""
    event_id: Optional[str] = None
    at: Optional[str] = None
    amount: Optional[int] = None
    category: Optional[str] = None
    label: Optional[str] = None
    kind: Optional[str] = None
    op: Optional[str] = None
    app_id: Optional[str] = None
    tool_name: Optional[str] = None
    description: Optional[str] = None
    turn_id: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _sdl_canon(cls, data):
        if isinstance(data, dict):
            data.setdefault("id", str(data.get("id") or data.get("event_id") or ""))
            amt = data.get("amount") or 0
            sign = "+" if int(amt) > 0 else ""
            data.setdefault("title", f"{data.get('label') or data.get('category') or 'Entry'} ({sign}{amt:,})")
        return data


class LedgerPageEntity(sdl.EntityList[LedgerEntryEntity]):
    """Paginated ledger page from /v1/billing/ledger."""
    next_cursor: Optional[str] = None
    timezone: Optional[str] = None


class LedgerSummaryBucket(sdl.Entity):
    """One aggregated bucket from /v1/billing/ledger/summary."""
    key: Optional[str] = None
    label: Optional[str] = None
    kind: Optional[str] = None
    amount: Optional[int] = None
    rows: Optional[int] = None
    calls: Optional[int] = None
    cost_usd: Optional[float] = None

    @model_validator(mode="before")
    @classmethod
    def _sdl_canon(cls, data):
        if isinstance(data, dict):
            data.setdefault("id", str(data.get("key") or ""))
            data.setdefault("title", data.get("label") or str(data.get("key") or ""))
        return data


class LedgerSummaryEntity(sdl.EntityList[LedgerSummaryBucket]):
    """Aggregated ledger breakdown from /v1/billing/ledger/summary."""
    group_by: Optional[str] = None
    total_amount: Optional[int] = None
    total_rows: Optional[int] = None
    timezone: Optional[str] = None
