"""Billing v2.0.0 · Enterprise billing dashboard — system extension."""
from __future__ import annotations

import sys, os
_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _dir)
for _m in [k for k in sys.modules if k in (
    "app", "gateway_billing", "payment_providers",
    "handlers", "handlers_payment", "handlers_money", "handlers_bulk", "handlers_account", "skeleton",
    "queries", "queries_analytics", "queries_llm_usage", "models", "models_account", "account_data", "formatters",
    "tray",
    "panels", "view_specs", "panels_topup", "panels_analytics", "panels_ledger",
    "panels_account", "panels_account_sections", "panels_dashboard", "panels_tabs", "panels_tabs_helpers",
    "panels_tabs_llm", "panels_views",
    "panels_center", "panels_right",
)]:
    del sys.modules[_m]

from app import ext, chat  # noqa: F401

import handlers           # noqa: F401
import handlers_payment   # noqa: F401
import handlers_money     # noqa: F401  (registers guarded write/destructive tools)
import handlers_bulk      # noqa: F401  (bulk card removal — many saved cards, one call)
import handlers_account   # noqa: F401  (registers parity tools: plans/auto-topup/portal/cancel/profile)
import skeleton           # noqa: F401
import tray               # noqa: F401  (system tray item: credit balance)
import panels             # noqa: F401
import panels_dashboard   # noqa: F401
import panels_tabs        # noqa: F401
import panels_views       # noqa: F401

from view_specs import register_view_specs  # noqa: E402
register_view_specs(ext)
