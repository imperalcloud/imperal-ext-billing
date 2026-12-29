"""Shared canonical gateway sample payloads and UI tree helpers for Billing v2.11.0 tests."""
from __future__ import annotations

import json

from imperal_sdk.ui.base import UINode


def walk_nodes(node):
    """Yield every serialized UINode dict {type, props} in a declarative UI tree."""
    if isinstance(node, UINode):
        node = node.to_dict()
    if isinstance(node, dict):
        if "type" in node and isinstance(node.get("props"), dict):
            yield node
        for v in node.values():
            yield from walk_nodes(v)
    elif isinstance(node, (list, tuple)):
        for item in node:
            yield from walk_nodes(item)


def walk_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, UINode):
        yield from walk_strings(obj.to_dict())
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from walk_strings(v)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            yield from walk_strings(item)


def assert_valid_ui_tree(node):
    assert isinstance(node, UINode)
    serialized = json.dumps(node.to_dict())
    assert len(serialized) > 20
    for s in walk_strings(node):
        assert "\u2014" not in s, f"Long em-dash found in UI text: {s!r}"
        assert "\u2013" not in s, f"Long en-dash found in UI text: {s!r}"


SAMPLE_PROVIDERS_MULTI = [
    {
        "id": "stripe",
        "label": "Card & Wallet (Stripe)",
        "kind": "card",
        "flow": "embedded_elements",
        "enabled": True,
        "is_default": True,
        "capabilities": {
            "topup": True, "subscriptions": True, "saved_methods": True,
            "off_session": True, "auto_topup": True, "setup_intent": True,
            "billing_portal": True, "refunds": True, "currencies": ["usd"],
        },
        "client_config": {},
    },
    {
        "id": "paypal",
        "label": "PayPal",
        "kind": "wallet",
        "flow": "redirect",
        "enabled": True,
        "is_default": False,
        "capabilities": {
            "topup": True, "subscriptions": False, "saved_methods": False,
            "off_session": False, "auto_topup": False, "setup_intent": False,
            "billing_portal": False, "refunds": True, "currencies": ["usd"],
        },
        "client_config": {},
    },
    {
        "id": "cryptomus",
        "label": "Cryptomus (Crypto)",
        "kind": "crypto",
        "flow": "invoice",
        "enabled": True,
        "is_default": False,
        "capabilities": {
            "topup": True, "subscriptions": False, "saved_methods": False,
            "off_session": False, "auto_topup": False, "setup_intent": False,
            "billing_portal": False, "refunds": False, "currencies": ["usd", "usdt"],
        },
        "client_config": {},
    },
]

SAMPLE_TOPUP_CONFIG = {
    "publishable_key": "pk_test_123",
    "tiers": [
        {"tokens": 5000, "price_cents": 500, "label": "$5"},
        {"tokens": 20000, "price_cents": 2000, "label": "$20"},
        {"tokens": 50000, "price_cents": 5000, "label": "$50"},
    ],
    "custom_min_cents": 100,
    "custom_max_cents": 100000,
    "token_rate": 1000,
    "providers": SAMPLE_PROVIDERS_MULTI,
}

SAMPLE_WALLET = {
    "balance": 123000,
    "sub": 40000,
    "purchased": 83000,
    "plan": "pro",
    "cap": 250000,
    "included_tokens": 50000,
}

SAMPLE_SPEND = {
    "series": [
        {"day": "2026-12-27", "credits": 1200},
        {"day": "2026-12-28", "credits": 2400},
        {"day": "2026-12-29", "credits": 850},
    ],
    "totals": {"today": 850, "yesterday": 2400, "month": 18400, "all": 94200},
    "from": "2026-12-01",
    "to": "2026-12-29",
    "timezone": "Europe/Kyiv",
}

SAMPLE_LEDGER_SUMMARY_CAT = {
    "group_by": "category",
    "from": "2026-12-01",
    "to": "2026-12-29",
    "timezone": "Europe/Kyiv",
    "items": [
        {
            "key": "model/work", "label": "AI Model (Work)", "kind": "spend",
            "amount": -14200, "rows": 32, "calls": 88, "cost_usd": 14.2, "provider_cost_usd": 0.0,
        },
        {
            "key": "apps/tasks/create_task/write", "label": "Tasks - create_task",
            "kind": "spend", "amount": -4200, "rows": 14,
        },
        {
            "key": "topups", "label": "Credit Top-Ups", "kind": "income",
            "amount": 50000, "rows": 1,
        },
    ],
    "total": {"amount": 31600, "rows": 47},
}

SAMPLE_LEDGER_SUMMARY_APP = {
    "group_by": "app",
    "from": "2026-12-01",
    "to": "2026-12-29",
    "timezone": "Europe/Kyiv",
    "items": [
        {"key": "__llm__", "amount": -14200, "rows": 32},
        {"key": "tasks", "amount": -4200, "rows": 14},
    ],
    "total": {"amount": -18400, "rows": 46},
}

SAMPLE_LEDGER_SUMMARY_TURN = {
    "group_by": "turn",
    "from": "2026-12-01",
    "to": "2026-12-29",
    "timezone": "Europe/Kyiv",
    "items": [
        {"key": "turn_abc_1", "amount": -620, "rows": 3},
        {"key": "turn_abc_2", "amount": -310, "rows": 2},
    ],
    "total": {"amount": -930, "rows": 5},
}

SAMPLE_LEDGER_PAGE = {
    "items": [
        {
            "id": 9001, "event_id": "evt_9001", "at": "2026-12-29T16:15:00Z",
            "amount": -420, "category": "model/work", "category_path": ["model", "work"],
            "label": "AI Model (Work)", "kind": "spend", "op": "charge", "reason": "llm",
            "app_id": "__llm__", "tool_name": None, "action_type": None,
            "description": "Turn model batch", "turn_id": "turn_abc_1", "of_key": None,
        },
        {
            "id": 9000, "event_id": "evt_9000", "at": "2026-12-28T10:00:00Z",
            "amount": 50000, "category": "topups", "category_path": ["topups"],
            "label": "Credit Top-Ups", "kind": "income", "op": "credit", "reason": "topup",
            "app_id": None, "tool_name": None, "action_type": None,
            "description": "Stripe top-up $50", "turn_id": None, "of_key": None,
        },
    ],
    "next_cursor": "cur_page_2",
    "page_size": 50,
    "timezone": "Europe/Kyiv",
}

SAMPLE_LEDGER_DETAIL = {
    **SAMPLE_LEDGER_PAGE["items"][0],
    "parent": None,
    "refunds": [
        {
            "id": 9002, "event_id": "evt_9002", "at": "2026-12-29T16:16:00Z",
            "amount": 20, "category": "refunds/model/work", "label": "Refund - AI Model",
            "kind": "refund", "op": "refund",
        }
    ],
    "refunded": 20,
    "calls": [
        {
            "call_id": "call_1", "at": "2026-12-29T16:14:58Z", "model": "claude-sonnet-4-6",
            "provider": "anthropic", "purpose": "turn", "kind": "work", "surface": "terminal",
            "fresh_in": 1200, "cache_read": 8000, "cache_write_5m": 0, "cache_write_1h": 0,
            "out": 450, "cost_usd": 0.042, "credits": 420, "byollm": False, "cancelled": False,
        }
    ],
    "calls_total": {"credits": 420, "cost_usd": 0.042},
    "earnings": None,
}
