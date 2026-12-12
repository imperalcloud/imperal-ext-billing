"""Billing spec K.3 (2026-12-12): the LLM Costs tab shows the user's recorded model calls in the one form -- in,
cache, write, out, credits -- cut by day, task or model, with the service part apart; never a guessed figure."""
from __future__ import annotations

import asyncio
from unittest import mock

import panels_tabs_llm as t
import queries_llm_usage as q

BY_PURPOSE = {"group_by": "purpose", "items": [
    {"key": "code", "calls": 10, "fresh_in": 3100, "cache_read": 12000, "cache_write": 0, "out": 900, "credits": 400},
    {"key": "judge", "calls": 4, "fresh_in": 800, "cache_read": 0, "cache_write": 0, "out": 100, "credits": 71}],
    "total": {"calls": 14, "fresh_in": 3900, "cache_read": 12000, "cache_write": 0, "out": 1000, "credits": 471}}


def test_the_one_form():
    assert t.split_line({"fresh_in": 3100, "cache_read": 12000, "cache_write": 0, "out": 100, "credits": 71}) == \
        "in 3.1k · cache 12k · write 0 · out 100 · 71 credits"
    assert t._k(2_400_000) == "2.4M"


def test_service_tasks_are_summed_apart_and_marked():
    s = t.service_part(BY_PURPOSE)
    assert s["credits"] == 71 and s["calls"] == 4
    rows = t.rows_of(BY_PURPOSE, "purpose")
    assert [r["key"] for r in rows] == ["code", "judge (service)"]


def _render(cut, usage=BY_PURPOSE):
    with mock.patch.object(q, "get_llm_usage", mock.AsyncMock(return_value=usage)) as g:
        tree = asyncio.run(t._build_llm_costs("imp_u_a", "30d", cut=cut))
    return str(tree.to_dict()), g


def test_the_tab_reads_the_users_own_rows_by_the_chosen_cut():
    dumped, g = _render("model")
    calls = [c.args for c in g.await_args_list]
    assert ("imp_u_a", 30, "model") in calls and ("imp_u_a", 30, "purpose") in calls
    assert "Total: in 3.9k · cache 12k · write 0 · out 1k · 471 credits" in dumped
    assert "Service (judges, checks, memory, routing): in 800" in dumped and "Work: in 3.1k" in dumped


def test_no_figures_when_the_gateway_cannot_be_read():
    dumped, _ = _render("day", usage=None)
    assert "Model usage not readable now" in dumped and "credits" not in dumped.split("Model usage")[1][:200]


def test_the_usage_read_asks_the_admin_door_for_this_user_only():
    seen = []

    async def fake(path, timeout=5.0):
        seen.append(path)
        return {"items": [], "total": {}}
    import app
    with mock.patch.object(app, "gateway_get", fake):
        out = asyncio.run(q.get_llm_usage("imp_u_a", 7, "day"))
    assert out == {"items": [], "total": {}}
    assert seen == ["/v1/internal/billing/llm-usage?user_id=imp_u_a&days=7&group_by=day"]
    assert asyncio.run(q.get_llm_usage("", 7, "day")) is None
