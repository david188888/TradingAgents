"""Offline experiment preflight. No subcommand dispatches a run or fetches data."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from tradingagents.dataflows.native_valuation import SNAPSHOT_SOURCE
from tradingagents.dataflows.ticker_utils import to_tushare_symbol
from tradingagents.research.native_valuation import valuation_content
from tradingagents.research.source_families import PRICE_SOURCES

AB_MODELS = {
    condition: {"model": "deepseek-v4.1-flash-1017", "challenge_enabled": condition == "B",
                "jev_verification_enabled": False}
    for condition in ("A", "B")
}
C_DRAFT = {**AB_MODELS['B'], 'jev_verification_enabled': True, 'jev_model': None,
           'jev_fallback_model': None, 'jev_threshold_support': None,
           'jev_threshold_conflict': None, 'jev_study_profile_sha256': None}
MARKET_CAPABILITIES = ("price_history", "valuation", "peer_context")
DEVELOPMENT_TICKERS = {'002130.SZ', '300750.SZ'}
SHANGHAI = ZoneInfo('Asia/Shanghai')


def _cny(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,8}(\.[0-9]{1,8})?", value):
        raise ValueError("CNY amounts must be nonnegative decimal strings")
    return Decimal(value)


def plan_ab(manifest):
    return _plan(manifest, include_c=False)


def plan_abc(manifest):
    return _plan(manifest, include_c=True)


def _plan(manifest, *, include_c):
    if manifest["status"] != "draft" or manifest["seeds"] != [1, 2] or any(
        type(seed) is not int for seed in manifest["seeds"]
    ):
        raise ValueError("preflight requires a draft manifest with seed indices [1, 2]")
    cutoff = manifest["cutoff_date"]
    if cutoff is not None and (not isinstance(cutoff, str) or date.fromisoformat(cutoff).isoformat() != cutoff):
        raise ValueError("cutoff_date must be null or YYYY-MM-DD")
    conditions = dict(manifest["conditions"])
    c = conditions.pop("C", None)
    if conditions != AB_MODELS or any(type(config[key]) is not bool for config in conditions.values()
                                      for key in ("challenge_enabled", "jev_verification_enabled")):
        raise ValueError("A/B must use the same model, Jev off, and differ only in Challenge")
    if include_c:
        if c != C_DRAFT or c['challenge_enabled'] is not True or c['jev_verification_enabled'] is not True:
            raise ValueError("draft C must use the shared model with Challenge and Jev on, no fallback, and lock fields unset")
        conditions['C'] = c
    companies = manifest["companies"]
    tickers = [company["ticker"] for company in companies]
    if (len(tickers) != 8 or len(set(tickers)) != 8 or DEVELOPMENT_TICKERS.intersection(tickers)
            or not all(re.fullmatch(r"\d{6}\.(SH|SZ)", ticker) for ticker in tickers)):
        raise ValueError("expected eight unique held-out A-share tickers, excluding the development tickers")
    groups, refs = defaultdict(set), Counter()
    strata = Counter()
    for company in companies:
        tier, industry, ref = company["tier"], company["industry"], company["external_reference"]
        if tier not in {"popular", "cold"} or not industry or type(ref) is not bool:
            raise ValueError("invalid industry stratum or external reference marker")
        groups[tier].add(industry)
        strata[tier, industry] += 1
        refs[tier, industry] += ref
    if (any(len(groups[tier]) != 2 for tier in ("popular", "cold"))
            or groups["popular"] & groups["cold"]
            or any(count != 2 or refs[key] != 1 for key, count in strata.items())):
        raise ValueError("expected four distinct two-company strata with one reference each")

    tasks = []
    for ticker in tickers:
        for seed in manifest["seeds"]:
            stem = f"{ticker}/s{seed}"
            parent = f"{stem}/freeze"
            tasks.append({"task_id": parent, "kind": "freeze", "depends_on": None,
                          "ticker": ticker, "seed": seed})
            tasks.extend({"task_id": f"{stem}/{condition}", "kind": condition, "depends_on": parent,
                          "ticker": ticker, "seed": seed} for condition in sorted(conditions))
    counts = Counter(task["kind"] for task in tasks)
    guard = manifest["budget_guard"]
    total_cap, single_cap = _cny(guard["max_total_cny"]), _cny(guard["max_single_run_cny"])
    if not 0 < single_cap <= total_cap:
        raise ValueError("invalid single-run or batch limit")
    reserves = manifest["reservations_cny"]
    budget = {"status": "unknown", "scenario_total_cny": None, "max_total_cny": str(total_cap),
              "max_single_run_cny": str(single_cap)}
    if reserves is not None:
        if set(reserves) != set(counts):
            raise ValueError(f"scenario must explicitly reserve {', '.join(counts)} amounts")
        amounts = {kind: _cny(reserves[kind]) for kind in counts}
        if not all(amounts.values()):
            raise ValueError("scenario reservations must be positive")
        total = sum(counts[kind] * value for kind, value in amounts.items())
        exceeded = [kind for kind, value in amounts.items() if value > single_cap]
        budget.update(status="over_limit" if total > total_cap or exceeded else "within_scenario",
                      scenario_total_cny=str(total), per_run_limit_exceeded=exceeded,
                      total_limit_exceeded=total > total_cap)
    return {"scope": "draft_A_B_C_only" if include_c else "draft_A_B_only",
            "dispatch_supported": False, "cutoff_date": cutoff, "counts": dict(counts),
            "conditions": conditions, "budget": budget, "tasks": tasks}


def _linked_sources(catalog, names):
    linked = {source_id for card in catalog.get("evidence", ()) for source_id in card["source_ids"]}
    return [source for source in catalog.get("sources", ()) if source["source_name"] in names
            and source["evidence_id"] in linked and source["availability"] == "available" and source.get("content")]


def _settled_snapshot(source, ticker, cutoff):
    try:
        payload = valuation_content(json.loads(source["content"]["text"]), SNAPSHOT_SOURCE,
                                    to_tushare_symbol(ticker), date.fromisoformat(cutoff))
        return payload["as_of"] == cutoff and payload.get("quote_basis") == "settled_session_snapshot"
    except (ValueError, KeyError, TypeError):
        return False


def market_preflight(state):
    admissions = {row["capability"]: row for row in state.get("native_source_admission", [])}
    market = {}
    for name in MARKET_CAPABILITIES:
        row = admissions.get(name, {})
        market[name] = {"status": row.get("status", "not_recorded"), "sources": row.get("sources", []),
                        "degradations": row.get("degradations", []), "attempts": [
            {key: attempt[key] for key in ("vendor", "key", "status", "code") if key in attempt}
            for attempt in row.get("detail", {}).get("attempts", [])
        ]}
    frozen = state.get("insight.initial_frozen")
    catalogs = frozen["catalogs"] if frozen is not None else state.get("insight.catalogs", {})
    price_catalog = catalogs.get("market_context")
    cardinality = None if price_catalog is None else {key: len(price_catalog.get(key, ()))
                                                     for key in ("evidence", "numbers")}
    identity = state["identity"]
    ticker, cutoff = identity["ticker"], identity["cutoff"]
    price_admission = market["price_history"]
    price_detail = admissions.get("price_history", {}).get("detail", {})
    price_sources = PRICE_SOURCES.intersection(price_admission["sources"])
    price_checks = {
        "admitted": price_admission["status"] == "qualified" and bool(price_sources),
        "complete_through_cutoff": price_detail.get("window_covered") is True
        and price_detail.get("pit_status") == "verified" and price_detail.get("actual_end") == cutoff,
        "linked_in_market_context": bool(_linked_sources(price_catalog or {}, price_sources)),
    }
    valuation = market["valuation"]
    snapshot_sources = _linked_sources(catalogs.get("operating_quality", {}), {SNAPSHOT_SOURCE})
    valuation_checks = {
        "snapshot_admitted": valuation["status"] in {"qualified", "partial"}
        and SNAPSHOT_SOURCE in valuation["sources"],
        "linked_settled_snapshot_on_cutoff": any(_settled_snapshot(source, ticker, cutoff)
                                                  for source in snapshot_sources),
    }
    checks = {"price_history": price_checks, "valuation_snapshot": valuation_checks}
    blockers = [f"{rule}.{name}" for rule, criteria in checks.items() for name, ok in criteria.items() if not ok]
    return {"run_id": state["run_id"], "ticker": ticker, "cutoff_date": cutoff,
            "initial_frozen": frozen is not None, "market_catalog_size": cardinality,
            "admissions": market, "checks": checks, "blockers": blockers, "market_inputs_present": not blockers}


def project_market_capture(saved):
    from tradingagents.research.evidence_freeze import FrozenEvidenceDraft
    from tradingagents.research.native_record import build_native_record

    draft = FrozenEvidenceDraft.model_validate(saved["draft"])
    record = build_native_record(draft, saved["context"], mode="company_research", include_coverage=True,
                                 include_valuation=True, include_minimum=True, include_basics=True,
                                 include_structured_financial=True)
    return draft, record


def market_preflight_capture(path):
    """Replay a saved source-only preflight through the production evidence projection."""
    return market_preflight_projection(*project_market_capture(json.loads(path.read_text(encoding="utf-8"))))


def market_preflight_projection(draft, record):
    from tradingagents.research.insights import build_insight_catalog
    from tradingagents.research.native_policy import fact_views

    return market_preflight({
        "run_id": draft.run_id,
        "identity": {"ticker": draft.ticker, "cutoff": draft.cutoff},
        "native_source_admission": [cap.model_dump(mode="json") for cap in draft.capabilities],
        "insight.catalogs": {role: build_insight_catalog(record, facts=facts).model_dump(mode="json")
                             for role, facts in fact_views(record, valuation=True).items()},
    })


def _unique_json_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError('duplicate archive keys')
    return value


def _read_capture_file(path):
    raw = path.read_bytes()
    value = json.loads(raw, object_pairs_hook=_unique_json_object)
    if not isinstance(value, dict):
        raise ValueError('expected an archived JSON object')
    return value, sha256(raw).hexdigest()


def _session_time(value, cutoff):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.astimezone(SHANGHAI).date().isoformat() != cutoff:
        raise ValueError('capture timestamp falls outside the candidate Shanghai session')
    return stamp.astimezone(SHANGHAI)


def inspect_session_capture(directory, ticker, cutoff):
    """Validate a source-only archive and return its reproducible core admission proof."""
    receipt, receipt_hash = _read_capture_file(directory / 'preflight.json')
    saved, capture_hash = _read_capture_file(directory / 'captured.json')
    if receipt['capture_sha256'] != capture_hash:
        raise ValueError('capture SHA-256 differs from its receipt')
    if (receipt['ticker'], receipt['cutoff'], receipt['last_session'], receipt['current_session']) != (
        ticker, cutoff, cutoff, cutoff
    ) or receipt['cutoff_session_confirmed'] is not True:
        raise ValueError('receipt does not confirm the requested security and session')
    if any(type(receipt[key]) is not int or receipt[key] != 0 for key in ('model_calls', 'paid_source_calls')):
        raise ValueError('receipt is not for a source-only public capture')
    started = _session_time(receipt['started_at'], cutoff)
    ended = _session_time(receipt['ended_at'], cutoff)
    if started.hour < 15 or ended < started:
        raise ValueError('capture interval must be after the Shanghai session closes')
    if not isinstance(saved['context'], dict):
        raise ValueError('expected archived source payloads by evidence ID')
    draft, record = project_market_capture(saved)
    if (draft.run_id, draft.ticker, draft.cutoff) != (receipt['run_id'], ticker, cutoff):
        raise ValueError('frozen evidence identity differs from its receipt')
    if len({cap.capability for cap in draft.capabilities}) != len(draft.capabilities):
        raise ValueError('duplicate capability admission')
    if set(saved['context']) != {item['evidence_id'] for item in draft.evidence}:
        raise ValueError('frozen evidence and payload IDs differ')
    if any(not started <= _session_time(item['captured_at'], cutoff) <= ended for item in draft.evidence):
        raise ValueError('source captured outside the archived interval')

    market = market_preflight_projection(draft, record)
    available = {item.evidence_id for item in record.evidence if item.availability == 'available' and item.content}
    linked = {item['capability'] for item in draft.evidence if item['evidence_id'] in available}
    coverage = {cap.capability: cap.status.value for cap in draft.capabilities}
    blockers = list(market['blockers'])
    for name in ('security_identity', 'fundamentals', 'event_coverage'):
        status = coverage.get(name)
        usable = status == 'qualified' and name in linked
        if name == 'security_identity':
            usable = usable and 'security_identity_unqualified' not in record.limitations
        if not usable and not (name == 'event_coverage' and status == 'covered_no_matching'):
            blockers.append(f'{name}.core_coverage')
    return {'capture_run_id': draft.run_id, 'capture_sha256': capture_hash, 'receipt_sha256': receipt_hash,
            'coverage': coverage, 'market_checks': market['checks'], 'blockers': blockers,
            'collection_error_type': receipt.get('collection_error_type')}


def batch_input_preflight(manifest, capture_root, cutoff):
    """Check all eight archives before admitting any; never lock a manifest or dispatch."""
    plan = plan_abc(manifest)
    if date.fromisoformat(cutoff).isoformat() != cutoff or plan['cutoff_date'] not in (None, cutoff):
        raise ValueError('candidate cutoff must be an ISO date consistent with the draft')
    companies = {}
    for company in manifest['companies']:
        ticker = company['ticker']
        try:
            proof = inspect_session_capture(capture_root / ticker, ticker, cutoff)
        except FileNotFoundError:
            proof = {'blockers': ['archive.missing']}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            # Schema errors may include source content. Keep the report safe to share.
            proof = {'blockers': ['archive.invalid'], 'error_type': type(exc).__name__}
        companies[ticker] = proof
    admitted = sum(not proof['blockers'] for proof in companies.values())
    return {'scope': 'core_source_admission', 'candidate_cutoff_date': cutoff,
            'companies': companies, 'admitted': admitted, 'checked': len(companies),
            'all_core_inputs_admitted': admitted == len(companies), 'dispatch_supported': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    planners = {"plan-ab": plan_ab, "plan-abc": plan_abc}
    for command in planners:
        subs.add_parser(command).add_argument("--manifest", required=True, type=Path)
    batch = subs.add_parser('batch-input-preflight')
    batch.add_argument('--manifest', required=True, type=Path)
    batch.add_argument('--capture-root', required=True, type=Path)
    batch.add_argument('--candidate-cutoff', required=True)
    market = subs.add_parser("market-preflight")
    market_input = market.add_mutually_exclusive_group(required=True)
    market_input.add_argument("--run-store", type=Path)
    market_input.add_argument("--capture", type=Path, help="Saved captured.json from a source-only preflight")
    market.add_argument("--run-id")
    args = parser.parse_args()
    try:
        if args.command in planners:
            result = planners[args.command](json.loads(args.manifest.read_text(encoding="utf-8")))
        elif args.command == 'batch-input-preflight':
            result = batch_input_preflight(json.loads(args.manifest.read_text(encoding='utf-8')),
                                           args.capture_root, args.candidate_cutoff)
        elif args.capture is not None:
            if args.run_id is not None:
                parser.error("--run-id is only valid with --run-store")
            result = market_preflight_capture(args.capture)
        else:
            from tradingagents.runtime.research_checkpoint import load_checkpoint
            from tradingagents.runtime.store import RunStore, RunStoreError

            if args.run_id is None:
                parser.error("--run-id is required with --run-store")
            if not args.run_store.is_dir() or not (args.run_store / args.run_id).is_dir():
                parser.error("archived run store or run directory not found")
            try:
                state = load_checkpoint(RunStore(args.run_store), args.run_id)
            except RunStoreError as exc:
                parser.error(str(exc))
            if state is None:
                parser.error("run has no committed checkpoint")
            result = market_preflight(state)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(f"invalid preflight input: {exc}")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 2 if args.command == 'batch-input-preflight' and not result['all_core_inputs_admitted'] else 0


if __name__ == "__main__":
    raise SystemExit(main())
