"""Billing · the user's recorded model calls (billing spec K.3), from the gateway that recorded and charged them."""
from __future__ import annotations

from urllib.parse import quote


async def get_llm_usage(user_id: str, days: int, group_by: str) -> dict | None:
    """``{group_by, items, total}`` for this user over ``days``, or None when the gateway could not be read (the
    panel then shows no figures rather than guessed ones). Same rows as the admin's spend card."""
    from app import gateway_get
    if not user_id:
        return None
    data = await gateway_get(f"/v1/internal/billing/llm-usage?user_id={quote(user_id, safe='')}"
                             f"&days={int(days)}&group_by={quote(group_by, safe='')}")
    return data if isinstance(data, dict) and "items" in data else None
