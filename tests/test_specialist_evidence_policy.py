"""valuation-to-market-v1: valuation evidence, anchors and cards move to market_context for new runs only."""
from types import SimpleNamespace

from tests.test_insight_context import setup
from tests.test_minimum_evidence import record as minimum_record
from tests.test_native_valuation import valuation_fixture
from tests.test_search_budget import Journal
from tradingagents.dataflows.capability_catalog import load_capability_catalog
from tradingagents.execution.capability_gateway import execute_capability_requests
from tradingagents.execution.models import AnalysisRequest
from tradingagents.execution.native_runner import (
    capability_supplement_policy,
    native_identity,
    validate_native_resume,
)
from tradingagents.research.insights import build_insight_catalog
from tradingagents.research.native_policy import fact_views
from tradingagents.research.native_record import build_native_record
from tradingagents.research.native_versions import SPECIALIST_EVIDENCE_POLICY

VALUATION_ANCHORS = ("snapshot.", "peer.", "forecast.", "check.valuation_context.", "valuation.")


def anchors(record, *, market_valuation):
    return {role: {n.anchor.definition_key for n in build_insight_catalog(record, facts=facts).numbers}
            for role, facts in fact_views(record, valuation=True, market_valuation=market_valuation).items()}


def test_forecast_peer_and_snapshot_facts_and_anchors_move_to_market():
    record = minimum_record()
    old, new = anchors(record, market_valuation=False), anchors(record, market_valuation=True)
    moved = {key for key in old["operating_quality"] if key.startswith(VALUATION_ANCHORS)}
    assert {key.split(".")[0] for key in moved} == {"snapshot", "peer", "forecast", "check"}
    assert not old["market_context"] and moved <= new["market_context"]
    assert not any(key.startswith(VALUATION_ANCHORS) for key in new["operating_quality"])
    assert new["operating_quality"] == old["operating_quality"] - moved
    # No anchor is dropped from every role by the move.
    assert set().union(*new.values()) == set().union(*old.values())


def test_valuation_assessment_anchors_keep_their_earnings_base_in_market():
    record = build_native_record(*valuation_fixture(), mode="company_research", include_valuation=True)
    old, new = anchors(record, market_valuation=False), anchors(record, market_valuation=True)
    assessment = {key for key in old["operating_quality"] if key.startswith("valuation.")}
    assert assessment and assessment <= new["market_context"]
    assert not any(key.startswith(("valuation.", "snapshot.")) for key in new["operating_quality"])
    views = fact_views(record, valuation=True, market_valuation=True)
    names = {s.evidence_id: s.source_name for s in record.evidence}
    shared = {f.claim_id for f in views["market_context"]} & {f.claim_id for f in views["operating_quality"]}
    assert shared and all(names[e] == "tushare.financial_statements"
                          for f in views["market_context"] if f.claim_id in shared for e in f.evidence_ids)
    assert set().union(*new.values()) == set().union(*old.values())


def ids(role, market_valuation):
    return {c.id for c in load_capability_catalog(role=role, market_valuation=market_valuation)}


def test_valuation_cards_are_market_only_under_the_new_policy():
    assert {"consensus_eps", "valuation_history"} <= ids("operating_quality", False)
    assert "consensus_eps" not in ids("market_context", False)
    assert {"consensus_eps", "valuation_history"} <= ids("market_context", True)
    assert not {"consensus_eps", "valuation_history"} & ids("operating_quality", True)
    assert ids("event_context", True) == ids("event_context", False)


def test_gateway_visibility_follows_the_frozen_policy():
    request = ({"capability_id": "consensus_eps", "query": "", "gap_reason": "缺机构预测"},)
    common = {"ticker": "002130.SZ", "cutoff": "2026-10-28", "ledger": Journal().ledger,
              "ensure_active": lambda: None}
    assert execute_capability_requests(request, role="market_context", **common).rejected == (
        "capability_not_visible:consensus_eps",)
    assert execute_capability_requests(request, role="operating_quality", market_valuation=True, **common).rejected == (
        "capability_not_visible:consensus_eps",)


def test_identity_freezes_policy_and_old_checkpoints_resume_with_old_routing(tmp_path):
    observer, journal, _ = setup(tmp_path)
    request = AnalysisRequest("002130.SZ", "2026-10-28")
    identity = native_identity(request)
    assert identity["specialist_evidence_policy"] == SPECIALIST_EVIDENCE_POLICY
    old_cards = capability_supplement_policy(market_valuation=False)
    assert identity["capability_supplement_policy"] != old_cards
    saved = {**{k: v for k, v in identity.items() if k != "specialist_evidence_policy"},
             "capability_supplement_policy": old_cards}
    journal.put("identity", saved)
    assert validate_native_resume(observer.store, observer.run_id, request) == saved
    course = AnalysisRequest("002130.SZ", "2026-10-28", effective_config={
        "course_archived_evidence_only": True, "evidence_search_enabled": False})
    assert "specialist_evidence_policy" not in native_identity(course)


def test_new_checkpoint_resumes_with_the_new_policy(tmp_path):
    observer, journal, _ = setup(tmp_path)
    request = AnalysisRequest("002130.SZ", "2026-10-28")
    journal.put("identity", native_identity(request))
    assert validate_native_resume(observer.store, observer.run_id, request)[
        "specialist_evidence_policy"] == SPECIALIST_EVIDENCE_POLICY


def test_replay_overlay_selects_old_or_new_evidence_view():
    from experiments.replay.evidence_boundary import child_request
    parent = {k: v for k, v in native_identity(AnalysisRequest("002130.SZ", "2026-10-28")).items()
              if k != "specialist_evidence_policy"}
    fork = SimpleNamespace(parent_identity={**parent, "research_question": None})
    _, new = child_request(fork, {})
    _, old = child_request(fork, {"specialist_evidence_policy": None})
    assert new["specialist_evidence_policy"] == SPECIALIST_EVIDENCE_POLICY
    assert "specialist_evidence_policy" not in old
    assert old["capability_supplement_policy"] == capability_supplement_policy(market_valuation=False)
