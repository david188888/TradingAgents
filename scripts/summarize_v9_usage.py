"""Read a saved V9 run and apply an explicitly selected experiment rate table."""

import argparse
import json
from decimal import Decimal
from pathlib import Path

from tradingagents.runtime.research_checkpoint import load_checkpoint
from tradingagents.runtime.store import RunStore

_COUNTERS = {
    "input_tokens": (),
    "output_tokens": (),
    "cached_tokens": ("input_token_details", "cache_read"),
    "cache_creation_tokens": ("input_token_details", "cache_creation"),
    "reasoning_tokens": ("output_token_details", "reasoning"),
}
_MILLION = Decimal(1_000_000)


def parse_rates(table):
    rates = {}
    for model, spec in table["models"].items():
        rates[model] = {key: Decimal(str(value)) for key, value in spec.items()}
        if not {"input", "output"} <= rates[model].keys() or any(
            not value.is_finite() or value < 0 for value in rates[model].values()
        ):
            raise ValueError(f"Invalid per-million-token rates for {model}")
    return rates


def subtotal(values):
    known = [value for value in values if value is not None]
    return {"priced_attempts": len(known), "known_subtotal": str(sum(known)) if known else None}


def _usage_of(record, saved_usage, phase):
    reported = saved_usage.get(phase, {})
    usage = {}
    for key, legacy in _COUNTERS.items():
        value = record.get(key)
        if value is None:
            value = reported.get(key)
        if value is None and legacy:
            value = (reported.get(legacy[0]) or {}).get(legacy[1])
        usage[key] = value if type(value) is int and value >= 0 else None
    return usage


def _cost(usage, model_rates):
    inp, out = usage["input_tokens"], usage["output_tokens"]
    read, write = usage["cached_tokens"], usage["cache_creation_tokens"]
    standard = adjusted = None
    if model_rates and inp is not None and out is not None:
        standard = (inp * model_rates["input"] + out * model_rates["output"]) / _MILLION
        if (read is not None and write is not None and read + write <= inp
                and {"cache_read", "cache_creation"} <= model_rates.keys()):
            # Only for rate scenarios where cache reads and writes are disjoint subsets of input.
            adjusted = ((inp - read - write) * model_rates["input"] + read * model_rates["cache_read"]
                        + write * model_rates["cache_creation"] + out * model_rates["output"]) / _MILLION
    return standard, adjusted


def jev_summary(checkpoint, jev_attempts):
    verifications = checkpoint.get("insight.jev_verifications", {}) or {}
    levels = {}
    for value in verifications.values():
        level = value.get("risk_level") or "jev_unknown"
        levels[level] = levels.get(level, 0) + 1
    clear = levels.get("jev_clear", 0)
    coverage = [(value.get("checked"), value.get("total")) for value in verifications.values()
                if value.get("total")]
    limits = sorted({value.get("candidate_limit") for value in verifications.values()
                     if value.get("candidate_limit")})
    models = sorted({f'{row["provider"]}/{row["model"]}' for row in jev_attempts
                     if row["provider"] and row["model"]})
    priced = [row["standard_price_reference"] for row in jev_attempts]
    return {
        "jev_total_insights": len(verifications),
        "jev_clear_count": clear,
        "jev_bypass_rate": clear / len(verifications) if verifications else None,
        "jev_high_risk_count": levels.get("jev_high_risk", 0),
        "jev_uncertain_count": levels.get("jev_uncertain", 0),
        "jev_failed_count": sum(key.startswith("jev_failed:") for key in checkpoint.get("gaps", ())) or
                            levels.get("jev_failed", 0),
        "jev_levels": levels,
        "jev_candidate_limits": limits,
        "jev_partial_coverage_count": sum(bool(value.get("partial_conflict_coverage"))
                                          for value in verifications.values()),
        "jev_mean_checked_ratio": (sum(checked / total for checked, total in coverage) / len(coverage)
                                   if coverage else None),
        "jev_models_used": models,
        "jev_usage_tokens": {key: {"known_attempts": sum(row[key] is not None for row in jev_attempts),
                                   "known_tokens": (sum(row[key] for row in jev_attempts if row[key] is not None)
                                                    if jev_attempts else None)} for key in _COUNTERS},
        "jev_attempts": len(jev_attempts),
        "jev_known_cost_subtotal": str(sum(Decimal(value) for value in priced if value is not None))
                                   if any(value is not None for value in priced) else None,
    }


def summarize(checkpoint, table, *, parent_checkpoint=None):
    rates = parse_rates(table)
    saved_usage = checkpoint.get("insight.model_usage", {})
    attempts, standard_costs, adjusted_costs, jev_attempts = [], [], [], []
    for record in checkpoint["records"]:
        logical = record["logical_call_id"]
        if not record["dispatched_at"] or not logical.startswith("insight."):
            continue
        phase = logical.removeprefix("insight.")
        stage = checkpoint.get(logical + ".structured", {})
        if logical.startswith("insight.jev_verify."):
            stage = checkpoint.get(logical + ".decisions", {}) or stage
        usage = _usage_of(record, saved_usage, phase)
        model_rates = rates.get(f'{stage.get("provider")}/{stage.get("model")}')
        standard, adjusted = _cost(usage, model_rates)
        if logical.startswith("insight.jev_verify."):
            jev_attempts.append({"stage": phase, "attempt_id": record["attempt_id"], "outcome": record["outcome"],
                                 "provider": stage.get("provider"), "model": stage.get("model"), **usage,
                                 "standard_price_reference": str(standard) if standard is not None else None})
            continue
        if logical.startswith("insight.search."):
            continue
        standard_costs.append(standard)
        adjusted_costs.append(adjusted)
        attempts.append({
            "stage": phase, "attempt_id": record["attempt_id"], "outcome": record["outcome"],
            "provider": stage.get("provider"), "model": stage.get("model"), **usage,
            "standard_price_reference": str(standard) if standard is not None else None,
            "cache_adjusted_estimate": str(adjusted) if adjusted is not None else None,
        })
    measured_cache = [
        (row["cached_tokens"], row["input_tokens"]) for row in attempts
        if row["cached_tokens"] is not None and row["input_tokens"] is not None
        and row["cached_tokens"] <= row["input_tokens"]
    ]
    cached = sum(hit for hit, _ in measured_cache)
    cache_input = sum(total for _, total in measured_cache)
    usage_totals = {}
    for key in _COUNTERS:
        values = [row[key] for row in attempts if row[key] is not None]
        usage_totals[key] = {"known_attempts": len(values), "known_tokens": sum(values) if values else None}
    own_cost = sum(value for value in standard_costs if value is not None) if standard_costs else None
    own_priced = all(value is not None for value in standard_costs) if standard_costs else None
    cost_split = {"upstream_cost_cny": None, "downstream_cost_cny": str(own_cost) if own_cost is not None else None,
                  "total_cost_cny": str(own_cost) if own_cost is not None and own_priced else None,
                  "own_cost_complete": own_priced}
    if parent_checkpoint is not None:
        # Reuse the parent's own priced attempts; partial pricing keeps the total unknown.
        parent_rates = parse_rates(table)
        priced = []
        for record in parent_checkpoint["records"]:
            logical = record["logical_call_id"]
            if not record["dispatched_at"] or not logical.startswith("insight.") or logical.startswith(
                    ("insight.jev_verify.", "insight.search.")):
                continue
            stage = parent_checkpoint.get(logical + ".structured", {})
            standard, _ = _cost(_usage_of(record, parent_checkpoint.get("insight.model_usage", {}),
                                          logical.removeprefix("insight.")),
                                parent_rates.get(f'{stage.get("provider")}/{stage.get("model")}'))
            priced.append(standard)
        upstream = sum(value for value in priced if value is not None) if priced else None
        cost_split = {"upstream_cost_cny": str(upstream) if upstream is not None else None,
                      "downstream_cost_cny": str(own_cost) if own_cost is not None else None,
                      "total_cost_cny": (str(Decimal(upstream) + own_cost)
                                         if upstream is not None and own_cost is not None
                                         and all(value is not None for value in priced) and own_priced else None),
                      "own_cost_complete": own_priced}
    return {
        "run_id": checkpoint["run_id"], "rate_table": table, "dispatched_insight_attempts": len(attempts),
        "jev": jev_summary(checkpoint, jev_attempts), "cost_split": cost_split,
        "usage": usage_totals,
        "cache_hit_rate": {"measured_attempts": len(measured_cache),
                           "input_tokens": cache_input if measured_cache else None,
                           "cached_tokens": cached if measured_cache else None,
                           "share": cached / cache_input if cache_input else None},
        "standard_price_reference": subtotal(standard_costs), "cache_adjusted_estimate": subtotal(adjusted_costs),
        "attempts": attempts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-root", type=Path, required=True)
    parser.add_argument("--rates", type=Path, required=True, help="Explicit scenario, not current provider pricing")
    parser.add_argument("--include-parent", action="store_true",
                        help="Add the experimental parent's upstream cost from its experiment lineage")
    parser.add_argument("run_id")
    args = parser.parse_args()
    if not args.runs_root.is_dir():
        parser.error("--runs-root must be an existing CLI or Web run store")
    store = RunStore(args.runs_root)
    checkpoint = load_checkpoint(store, args.run_id)
    if checkpoint is None:
        parser.error("No committed research checkpoint for this run")
    parent = None
    if args.include_parent:
        parent_run_id = (checkpoint.get("experiment_lineage") or {}).get("parent_run_id")
        if not parent_run_id:
            parser.error("--include-parent requires experiment lineage")
        parent = load_checkpoint(store, parent_run_id)
        if parent is None:
            parser.error("parent run has no committed checkpoint")
    print(json.dumps(summarize(checkpoint, json.loads(args.rates.read_text(encoding="utf-8")),
                               parent_checkpoint=parent),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
