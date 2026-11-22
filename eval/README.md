# Offline report evaluation

Run from the TradingAgents worktree. Every command here reads previously saved files; none calls a provider.

## 1. Normalize and screen one report (L0)

```bash
python -m eval.l0_rules --source-type tradingagents \
  --report /path/to/insight-research-v1/report.json --anon-id RPT-001 \
  --usage /path/to/usage.json --run-meta /path/to/run.json --out eval/artifacts/results
```

The native input is the saved `InsightReport` JSON, not reader Markdown. Outputs are the normalized Markdown and a per-report `.l0.json`. Native reports use their saved `catalogs.review` as the final reference namespace; local aliases are rebound by stable fact and anchor ID, and `E0`/`N0` mark a missing binding instead of matching an unrelated item that happened to reuse the alias.

For Claude Code pass `--source-type claude_code`, a Markdown `--report`, `--company-name`, `--ticker`, `--cutoff-date`, the shared official `--merged` catalog and the archived `--cc-evidence`. Use the five canonical headings or the supported Chinese aliases. The CC path has fixture coverage only, not an actual CC run. Only explicit URLs and quoted announcement titles are extracted, so an implicit source mention may go undetected.

L0 flags candidates, not verified leakage: before a period end a stated period is flagged even when the sentence is forward-looking, and after it the label alone does not date disclosure. Numeric matching is a same-unit search within 1% of saved values, plus the exact deterministic display of a saved anchor; it does not confirm the metric, date or source. Rates with zero mentions or citations are null. A known model-cost subtotal is never reported as complete cost.

## 2. Build blind packs

```bash
python -m eval.pack_builder --registry registry.json --out eval/artifacts \
  --members 3 --rates /path/to/rate-scenario.json
```

`registry.json` lists each saved report: `source_type`, `condition`, `seed`, `ticker`, `report`, and optionally `company_name`, `industry`, `tier`, `run_store`, `merged`, `cc_evidence`. Native reports get `cutoff_date` and company name from the saved record; CC entries must pass them. Choosing `--rates` reads committed telemetry through `scripts/summarize_v9_usage.py`, so a fork's cost is split into upstream and downstream instead of being guessed.

The command writes one self-contained `.md` per judgement task under `packs/…` (here `member_N/{single,pairwise}`), a `checklist.csv` per member, and `blind_key.json`. The key is the only identity map and is never uploaded. Anonymous IDs are shuffled by `--seed`; each pair's `FWD` and `REV` land with different members so they are always two separate conversations. The builder refuses to overwrite an existing blind key.

Pairs are formed only for the same ticker, cutoff and seed: `C` vs `B`, `B` vs `A`, `C` vs `CC`, `C` vs `K`. A comparison is skipped when either side lacks a saved official evidence catalog, because an external report must be judged against the same snapshot.

## 3. Validate returned JSON

```bash
python -m eval.validate_judge --outputs eval/artifacts/raw_judge_outputs \
  --blind-key eval/artifacts/blind_key.json
```

Markdown fences are stripped; schema, enum, score range, `anon_id`/`pair_id` and ticker are checked against the blind key, and JSON syntax errors report a line and column. Missing `FWD`/`REV` partners and the live position-consistency figure are printed.

## 4. Aggregate

```bash
python -m eval.aggregate --blind-key eval/artifacts/blind_key.json \
  --judge-outputs eval/artifacts/raw_judge_outputs --out eval/artifacts/results
```

Outputs `summary_main_table.tex`, `summary_external_ref.tex`, `summary_industry_2x2.tex` (when tiers exist), `jev_error_analysis.json` and `summary.json`.

Claim Error Rate counts `unsupported`, `contradicted` and `future_leakage`; `partial` appears only in the strict variant. Reports are averaged inside a company first, then across companies, and a two-seed spread is reported rather than pooled claim counts. Weighted quality uses 0.25/0.20/0.25/0.15/0.15. A pair counts as a win only when `FWD` and `REV` name the same report; otherwise it is a `Tie (position_flip)`, and `PositionConsistency` is reported alongside each win rate.

Jev bypass analysis reads the saved C run's checkpoint and maps judged error claims back to Insights by cited fact plus text similarity. Ambiguous matches stay unmapped and are counted, so a low denominator is visible rather than hidden. It reports the share of `jev_clear` Insights that later carried a judged error; it does not claim the screening caused or prevented it.
