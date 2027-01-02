"""Canonical Zero-Worker ViewSpec v1 declarations (Master Spec §5.2).

Pure JSON-serializable ViewSpec contracts rendered natively by @imperal/ui-kit/view-spec
(Panel, Webbee Desktop, Webbee Mobile) without invoking a Python worker per click.
"""
from __future__ import annotations

from typing import Any

VIEW_SPECS: list[dict[str, Any]] = [
    {
        "schema_version": 1,
        "view_id": "billing_sidebar",
        "title": "Billing",
        "subtitle": "Credits balance and active vault plan",
        "slot": "left",
        "icon": "CreditCard",
        "layout": "detail",
        "source": {
            "kind": "command",
            "command": "get_balance",
            "filters": {}
        },
        "columns": [],
        "fields": [
            {
                "name": "balance",
                "label": "Available Credits",
                "kind": "number",
                "required": False,
                "placeholder": "",
                "description": "",
                "options": [],
                "readonly": True
            },
            {
                "name": "plan",
                "label": "Current Plan",
                "kind": "text",
                "required": False,
                "placeholder": "",
                "description": "",
                "options": [],
                "readonly": True
            }
        ],
        "actions": [
            {
                "id": "buy_tokens",
                "label": "Top Up Credits",
                "command": "buy_tokens",
                "params": {},
                "variant": "primary",
                "icon": "Plus",
                "destructive": False,
                "scope": "global"
            },
            {
                "id": "change_plan",
                "label": "Change Plan",
                "command": "change_plan",
                "params": {},
                "variant": "secondary",
                "destructive": False,
                "scope": "global"
            }
        ],
        "blocks": [],
        "refresh": "on_signal",
        "refresh_signals": [
            "billing.balance_updated"
        ],
        "center_overlay": False,
        "priority": "critical",
        "skeleton": {
            "variant": "kv",
            "rows": 4
        }
    },
    {
        "schema_version": 1,
        "view_id": "billing_dashboard",
        "title": "Billing & Usage",
        "subtitle": "Modular payment providers, credit ledger, and plans",
        "slot": "center",
        "icon": "Wallet",
        "layout": "dashboard",
        "columns": [],
        "fields": [],
        "actions": [
            {
                "id": "topup",
                "label": "Add Credits",
                "command": "buy_tokens",
                "params": {},
                "variant": "primary",
                "icon": "Plus",
                "destructive": False,
                "scope": "global"
            },
            {
                "id": "manage_plan",
                "label": "Plans",
                "command": "change_plan",
                "params": {},
                "variant": "secondary",
                "destructive": False,
                "scope": "global"
            }
        ],
        "blocks": [
            {
                "id": "balance_metrics",
                "kind": "metrics",
                "title": "Wallet Overview",
                "source": {
                    "kind": "command",
                    "command": "get_balance",
                    "filters": {}
                },
                "columns": [],
                "fields": [],
                "actions": [],
                "priority": "critical",
                "skeleton": {
                    "variant": "metrics",
                    "rows": 2,
                    "columns": 3
                }
            },
            {
                "id": "ledger_table",
                "kind": "table",
                "title": "Credit Ledger",
                "source": {
                    "kind": "command",
                    "command": "get_ledger",
                    "filters": {},
                    "limit": 50
                },
                "columns": [
                    {
                        "key": "created_at",
                        "label": "Date",
                        "kind": "date",
                        "sortable": True,
                        "align": "left"
                    },
                    {
                        "key": "reason",
                        "label": "Reason",
                        "kind": "badge",
                        "sortable": False,
                        "align": "left"
                    },
                    {
                        "key": "delta",
                        "label": "Credits",
                        "kind": "number",
                        "sortable": False,
                        "align": "right"
                    },
                    {
                        "key": "balance_after",
                        "label": "Balance",
                        "kind": "number",
                        "sortable": False,
                        "align": "right"
                    }
                ],
                "fields": [],
                "actions": [
                    {
                        "id": "export_csv",
                        "label": "Export CSV",
                        "command": "export_csv",
                        "params": {},
                        "variant": "secondary",
                        "icon": "Download",
                        "destructive": False,
                        "scope": "global"
                    }
                ],
                "priority": "normal",
                "skeleton": {
                    "variant": "table",
                    "rows": 6,
                    "columns": 4
                }
            },
            {
                "id": "payments_table",
                "kind": "table",
                "title": "Payment History",
                "source": {
                    "kind": "command",
                    "command": "list_payments",
                    "filters": {},
                    "limit": 25
                },
                "columns": [
                    {
                        "key": "created_at",
                        "label": "Date",
                        "kind": "date",
                        "sortable": False,
                        "align": "left"
                    },
                    {
                        "key": "provider",
                        "label": "Provider",
                        "kind": "badge",
                        "sortable": False,
                        "align": "left"
                    },
                    {
                        "key": "amount_usd",
                        "label": "Amount",
                        "kind": "currency",
                        "sortable": False,
                        "align": "right"
                    },
                    {
                        "key": "status",
                        "label": "Status",
                        "kind": "badge",
                        "sortable": False,
                        "align": "left"
                    }
                ],
                "fields": [],
                "actions": [],
                "priority": "deferred",
                "skeleton": {
                    "variant": "table",
                    "rows": 4,
                    "columns": 4
                }
            }
        ],
        "refresh": "on_signal",
        "refresh_signals": [
            "billing.balance_updated"
        ],
        "center_overlay": False,
        "priority": "normal",
        "skeleton": {
            "variant": "card",
            "rows": 4
        }
    }
]


def register_view_specs(ext: Any) -> list[dict[str, Any]]:
    """Register canonical ViewSpec declarations on ``ext`` when the runtime SDK supports ``ext.views``."""
    try:
        from imperal_sdk.view_spec import validate_view_spec
        validated = [validate_view_spec(item) for item in VIEW_SPECS]
        views_map = getattr(ext, "views", None)
        if isinstance(views_map, dict):
            for spec in validated:
                views_map[spec.view_id] = spec
        return [spec.to_manifest() for spec in validated]
    except Exception:
        # Backward-compatible with pre-6.20 SDK worker venvs during rolling upgrades.
        return [dict(item) for item in VIEW_SPECS]
