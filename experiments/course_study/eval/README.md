# Offline report evaluation

Run from the repository root with `uv run`. Every command here reads previously saved files; none calls a provider.

## 1. Normalize and screen one report (L0)

```bash
python -m experiments.course_study.eval.l0_rules --source-type tradingagents \
  --report /path/to/insight-research-v1/report.json --anon-id RPT-001 \
  --usage /path/to/usage.json --run-meta /path/to/run.json --out experiments/course_study/eval/artifacts/results
```

The native input is the saved `InsightReport` JSON, not reader Markdown. Outputs are the normalized Markdown and a per-report `.l0.json`. Native reports use their saved `catalogs.review` as the final reference namespace, extended with the entries of older catalogs that accepted Insights stay bound to (`evaluation_catalog`; numeric anchor IDs change with each evidence snapshot, so an Insight not re-reviewed after a supplement cites anchors absent from the review catalog). Those entries get fresh refs after the review catalog's own. Local aliases are rebound by stable fact and anchor ID, and `E0`/`N0` mark a citation missing from the Insight's bound catalog instead of matching an unrelated item that happened to reuse the alias. L0, blind packs and aggregation use the same extended catalog.

For Claude Code pass `--source-type claude_code`, a Markdown `--report`, `--company-name`, `--ticker`, `--cutoff-date`, the shared official `--merged` catalog and the archived `--cc-evidence`. Use the five canonical headings or the supported Chinese aliases. The CC path has fixture coverage only, not an actual CC run. Only explicit URLs and quoted announcement titles are extracted, so an implicit source mention may go undetected.

L0 flags candidates, not verified leakage: a report name (年报, 半年报, 三季报, 季度报告 …) is flagged when its period ends after the cutoff, since the document cannot exist yet; a period mention (2026年四季度, 2026Q4, 下半年, 全年) only when the period starts after the cutoff; an explicit date when it is after the cutoff. A past report label alone does not date disclosure. Numeric matching is a same-unit search within 1% of saved values, plus the exact deterministic display of a saved anchor; it does not confirm the metric, date or source. Rates with zero mentions or citations are null. A known model-cost subtotal is never reported as complete cost.

## 2. Build blind packs

```bash
python -m experiments.course_study.eval.pack_builder --registry registry.json --out experiments/course_study/eval/artifacts \
  --members 3 --rates /path/to/rate-scenario.json
```

`registry.json` lists each saved report: `source_type`, `condition`, `seed`, `ticker`, `report`, and optionally `company_name`, `industry`, `tier`, `run_store`, `merged`, `cc_evidence`. Native reports get `cutoff_date` and company name from the saved record; CC entries must pass them. Choosing `--rates` reads committed telemetry through `scripts/summarize_v9_usage.py` (product telemetry summary), so a fork's cost is split into upstream and downstream instead of being guessed.

The command writes one self-contained `.md` per judgement task under `packs/…` (here `member_N/{single,pairwise}`), a `checklist.csv` per member, and `blind_key.json`. The key is the only identity map and is never uploaded. Single-report IDs are shuffled by `--seed`. Pair task IDs are opaque `PJT-…` values, and which member gets which order is also randomized. Keep `FWD`/`REV` private in the blind key and archive it with the exact packs and returned JSON; rebuilding creates fresh pair task IDs. For two or more members, the orders land with different members. Always use two separate conversations. The builder refuses to overwrite an existing blind key.

Pairs are formed only for the same ticker, cutoff and seed: `C` vs `B`, `B` vs `A`, `C` vs `CC`, `C` vs `K`. Both orders receive the same evidence block. Native pairs with unequal saved evidence catalogs are rejected rather than silently judging one report against the other's reference IDs. A comparison is skipped when either side lacks a saved official evidence catalog.

## 3. Validate returned JSON

```bash
python -m experiments.course_study.eval.validate_judge --outputs experiments/course_study/eval/artifacts/raw_judge_outputs \
  --blind-key experiments/course_study/eval/artifacts/blind_key.json
```

Markdown fences are stripped; schema, enum, score range, `anon_id`/`pair_id` and ticker are checked against the blind key, and JSON syntax errors report a line and column. Missing `FWD`/`REV` partners and the live position-consistency figure are printed.

## 4. Aggregate

```bash
python -m experiments.course_study.eval.aggregate --blind-key experiments/course_study/eval/artifacts/blind_key.json \
  --judge-outputs experiments/course_study/eval/artifacts/raw_judge_outputs --out experiments/course_study/eval/artifacts/results
```

Outputs `summary_main_table.tex`, `summary_cost_completeness.tex`, `summary_external_ref.tex` (all available paired comparisons, not necessarily external), `summary_industry_2x2.tex` (when tiers exist), `jev_error_analysis.json` and `summary.json`. Use a new output directory to preserve archived results.

Claim Error Rate counts `unsupported`, `contradicted` and `future_leakage`; `partial` appears only in the strict variant. Average reports within companies before averaging across companies. Seed 1 and Seed 2 claim error rates are shown separately; `seed_spread` is the absolute difference between their means when both cover the same companies. `mean_within_company_seed_spread` is the distinct mean of within-company absolute differences. Both `popular` and legacy `hot` are displayed as `hot` in the industry stratification. Weighted quality uses 0.25/0.20/0.25/0.15/0.15. A pair counts as a win only when `FWD` and `REV` name the same report; disagreements are labeled `Tie (position_flip)`, and `PositionConsistency` is reported alongside the outcomes. If some directions use different judges, disagreement cannot be attributed to order alone.

The cost/coverage table sums each condition's attributed upstream and downstream reference costs separately and shows the stand-alone total. Do not add condition totals to infer study spend: the same frozen upstream is attributed to more than one condition, and non-selected runs may still incur charges. Use the deduplicated ledger for study spend. Missing costs are not zero. Section completeness is the company-weighted mean fraction of nonempty sections; `All five` counts complete reports among those measured. Specialist success is the company-weighted mean fraction of roles completed.

Jev bypass analysis reads the saved C run's checkpoint and maps judged error claims back to Insights by cited fact plus text similarity. Ambiguous matches stay unmapped and are counted, so a low denominator is visible rather than hidden. It reports the share of `jev_clear` Insights that later carried a judged error; it does not claim the screening caused or prevented it.

## Jev model qualification

1. Use `python -m experiments.course_study.eval.jev_blind initial.json reviewer.json` with a saved upstream freeze. Give reviewers separate copies, not model scores, B critiques, revised Claims or run directories. Label each original Insight `may_skip` or `must_review`, citing the full evidence packet and recording a reason; insufficient evidence goes to review. Resolve disagreements independently before revealing scores.
2. Use non-study development companies to choose the support and conflict thresholds. Freeze the rule, risk tolerance and acceptance criteria **before** testing on separate companies. Never tune on the eight formal companies. Keep dated label provenance, split, protocol, candidate scope, counts and actual paired complete-report costs. Constructed errors are stress tests, not prevalence estimates.
3. Run `python -m experiments.course_study.eval.jev_acceptance acceptance.json` offline. Top-level keys: `profile` (fields of `Qualification` in `tradingagents/research/jev_gate.py`), `development_companies` (ticker list), `cases`. Each case supplies `ticker`, `id`, adjudicated `label`, `reason`, `model` (returned snapshot), `provider`, `context`, `protocol`, `candidate_limit`, `cited_covered`, `scores` and original `question_ids` (not derived from received answers). It rejects company overlap and reports pooled and per-company wrong/cleared counts, coverage and the exact profile digest. No clears means unknown risk, not zero risk. This tool neither establishes independence automatically nor promotes a model.
4. Review uncertainty, full-report quality/completion and net cost against the predeclared limits. Only then commit the validated `Qualification` plus its durable `validation_record` reference to the reviewed registry. A new question template, evidence selector/truncation semantics or input scope requires a new protocol/scope and requalification. Freeze the digest and exact model snapshot for each formal condition; never silently substitute a cheaper model mid-batch.
