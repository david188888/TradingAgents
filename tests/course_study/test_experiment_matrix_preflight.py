import json
from pathlib import Path

import pytest

from experiments.course_study.runners.run_experiment_matrix import (
    market_preflight,
    plan_ab,
    plan_abc,
)


@pytest.fixture
def manifest():
    path = Path(__file__).resolve().parents[2] / "experiments" / "course_study" / "manifest.draft.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize('cutoff', [None, '2026-11-27'])
def test_ab_keeps_one_parent_per_pair_and_unknown_cost(manifest, cutoff):
    result = plan_ab({**manifest, 'cutoff_date': cutoff})
    assert not result['dispatch_supported']
    assert result['cutoff_date'] == cutoff
    assert result["budget"]["status"] == "unknown"
    assert result["counts"] == {"freeze": 16, "A": 16, "B": 16}
    tasks = {task["task_id"]: task for task in result["tasks"]}
    assert len(tasks) == 48
    for parent in [t for t in tasks.values() if t["kind"] == "freeze"]:
        children = [t for t in tasks.values() if t["depends_on"] == parent["task_id"]]
        assert {t["kind"] for t in children} == {"A", "B"}
        assert all((t["ticker"], t["seed"]) == (parent["ticker"], parent["seed"]) for t in children)


def test_abc_is_draft_only_and_counts_each_shared_freeze_once(manifest):
    result = plan_abc(manifest)
    assert result['counts'] == dict.fromkeys(('freeze', 'A', 'B', 'C'), 16)
    assert result['cutoff_date'] == manifest['cutoff_date'] and not result['dispatch_supported']
    assert result['budget']['status'] == 'unknown'
    assert result['conditions']['C']['jev_study_profile_sha256'] is None
    assert result['conditions']['C']['jev_fallback_model'] is None
    tasks = {task['task_id']: task for task in result['tasks']}
    assert len(tasks) == 64
    for row in tasks.values():
        if row['kind'] != 'freeze':
            assert row['depends_on'] == f"{row['ticker']}/s{row['seed']}/freeze"
            assert tasks[row['depends_on']]['kind'] == 'freeze'
    manifest['reservations_cny'] = {'freeze': '2', 'A': '1', 'B': '2'}
    with pytest.raises(ValueError, match='reserve freeze, A, B, C'):
        plan_abc(manifest)
    manifest['reservations_cny']['C'] = '2.5'
    budget = plan_abc(manifest)['budget']
    assert budget['scenario_total_cny'] == '120.0'
    assert budget['status'] == 'within_scenario'


@pytest.mark.parametrize('field,value', [('jev_fallback_model', 'other'), ('jev_threshold_support', 0.85),
                                         ('jev_verification_enabled', 1)])
def test_abc_plan_rejects_non_draft_c(field, value, manifest):
    manifest['conditions']['C'][field] = value
    with pytest.raises(ValueError, match='draft C'):
        plan_abc(manifest)


@pytest.mark.parametrize(("reserves", "total", "status", "exceeded", "total_exceeded"), [
    ({"freeze": "1.5", "A": "2", "B": "4"}, "120.0", "within_scenario", [], False),
    ({"freeze": "1", "A": "1", "B": "6"}, "128", "over_limit", [], True),
    ({"freeze": "0.1", "A": "1", "B": "9"}, "161.6", "over_limit", ["B"], True),
])
def test_budget_counts_shared_freeze_once(manifest, reserves, total, status, exceeded, total_exceeded):
    manifest["reservations_cny"] = reserves
    budget = plan_ab(manifest)["budget"]
    assert (budget["scenario_total_cny"], budget["status"]) == (total, status)
    assert budget["per_run_limit_exceeded"] == exceeded
    assert budget["total_limit_exceeded"] == total_exceeded


@pytest.mark.parametrize("issue", ["partial_budget", "zero_budget", "duplicate", "dev_ticker", "bad_date", "contaminated"])
def test_rejects_incomplete_or_invalid_draft(manifest, issue):
    if issue == "partial_budget":
        manifest["reservations_cny"] = {"A": "0.1"}
    elif issue == "zero_budget":
        manifest["reservations_cny"] = {"freeze": "0", "A": "1", "B": "1"}
    elif issue == "duplicate":
        manifest["companies"][0]["ticker"] = manifest["companies"][1]["ticker"]
    elif issue == "dev_ticker":
        manifest["companies"][0]["ticker"] = "002130.SZ"
    elif issue == "bad_date":
        manifest["cutoff_date"] = "20261125"
    else:
        manifest["conditions"]["B"]["jev_verification_enabled"] = True
    with pytest.raises(ValueError):
        plan_ab(manifest)


@pytest.fixture
def market_state():
    cutoff = "2026-11-25"
    price_source = "tencent.sina_adjusted_daily"
    snapshot_source = "tencent.valuation_snapshot"

    def catalog(source_name, payload):
        return {"sources": [{"source_name": source_name, "evidence_id": source_name, "availability": "available",
                             "content": {"text": json.dumps(payload)}}],
                "evidence": [{"source_ids": [source_name]}], "numbers": []}

    snapshot = {"ts_code": "002130.SZ", "currency": "CNY", "as_of": cutoff,
                "quote_basis": "settled_session_snapshot", "quote_timestamp": cutoff + "T16:14:30+08:00",
                "quote_captured_at": cutoff + "T23:54:07+08:00", "price": 12.64, "pe_ttm": 14.75,
                "pb": 1.86, "total_market_cap_yi": 176.95}
    return {"run_id": "run-demo", "identity": {"ticker": "002130.SZ", "cutoff": cutoff},
            "native_source_admission": [
                {"capability": "price_history", "status": "qualified", "sources": [price_source],
                 "detail": {"actual_end": cutoff, "pit_status": "verified", "window_covered": True}},
                {"capability": "valuation", "status": "partial", "sources": [snapshot_source],
                 "degradations": ["valuation_history_unavailable"]},
            ],
            "insight.initial_frozen": {"catalogs": {
                "market_context": catalog(price_source, {"actual_end": cutoff}),
                "operating_quality": catalog(snapshot_source, snapshot),
            }}}


def test_market_accepts_partial_valuation_with_a_settled_snapshot(market_state):
    result = market_preflight(market_state)
    assert result["market_inputs_present"] and result["blockers"] == []
    assert result["admissions"]["valuation"]["status"] == "partial"
    assert result["admissions"]["peer_context"]["status"] == "not_recorded"


@pytest.mark.parametrize(("issue", "blocker"), [
    ("no_price_window", "price_history.complete_through_cutoff"),
    ("stale_prices", "price_history.complete_through_cutoff"),
    ("price_not_linked", "price_history.linked_in_market_context"),
    ("valuation_history_only", "valuation_snapshot.snapshot_admitted"),
    ("snapshot_not_linked", "valuation_snapshot.linked_settled_snapshot_on_cutoff"),
    ("stale_snapshot", "valuation_snapshot.linked_settled_snapshot_on_cutoff"),
    ("intraday_snapshot", "valuation_snapshot.linked_settled_snapshot_on_cutoff"),
])
def test_market_rejects_missing_stale_or_unsettled_inputs(market_state, issue, blocker):
    price, valuation = market_state["native_source_admission"]
    catalogs = market_state["insight.initial_frozen"]["catalogs"]
    if issue == "no_price_window":
        price["detail"]["window_covered"] = False
    elif issue == "stale_prices":
        price["detail"]["actual_end"] = "2026-11-24"
    elif issue == "price_not_linked":
        catalogs["market_context"]["evidence"][0]["source_ids"] = ["some_other_source"]
    elif issue == "valuation_history_only":
        valuation.update(status="qualified", sources=["tushare.valuation_history"])
        catalogs.pop("operating_quality")
    elif issue == "snapshot_not_linked":
        catalogs["operating_quality"]["evidence"].clear()
    else:
        content = catalogs["operating_quality"]["sources"][0]["content"]
        payload = json.loads(content["text"])
        if issue == "intraday_snapshot":
            payload["quote_basis"] = "unsettled_session_snapshot"
        else:
            payload.update(as_of="2026-11-24", quote_timestamp="2026-11-24T16:14:30+08:00")
        content["text"] = json.dumps(payload)
    result = market_preflight(market_state)
    assert not result["market_inputs_present"]
    assert blocker in result["blockers"]


def test_market_does_not_treat_missing_admission_as_empty_data(market_state):
    del market_state["native_source_admission"]
    result = market_preflight(market_state)
    assert result["admissions"]["price_history"]["status"] == "not_recorded"
    assert not result["market_inputs_present"]
