# Course study: frozen-input A/B/C review policies

Status: Current (research code; not part of the product workflow)

This folder holds the controlled experiment behind the CUHK-Shenzhen NLP 2026 final report
*TradingAgents: A Traceable Multi-Agent Workbench for Evidence-Grounded Equity Research*.
The product (CLI and Web V9 research) does not import anything from here.

## What the study compares

For each company and repeat, the upstream evidence and the specialists' initial Insights are
frozen once, then forked into three downstream policies:

| Condition | Review policy |
| --- | --- |
| A — No Challenge | initial Insights go straight to synthesis |
| B — Full Challenge | every eligible Insight is reviewed; the author replies once |
| C — Jev-gated Challenge | Jev screens each Insight; it bypasses review only if both support scores are ≥ 0.85, every conflict score is < 0.12, and the scan covers every cited card |

The C profile is fixed in [`tradingagents/experiments/course_profile.py`](../../tradingagents/experiments/course_profile.py)
and frozen into the run identity. It is a research profile, never a product qualification.

## Layout

| Path | Contents |
| --- | --- |
| [`runners/`](runners/) | batch runners: freeze, A/B/C forks, model metering, budget guards (`course_batch.py` drove the core runs) |
| [`eval/`](eval/README.md) | offline evaluation: L0 checks, blind judge packs, judge-output validation, aggregation |
| [`manifest.draft.json`](manifest.draft.json) | company roster, industries, attention tiers and repeats |
| [`docs/`](docs/) | the dated A/B matrix preflight plan (historical) |
| `../../tradingagents/experiments/` | frozen-input fork (`fork.py`) and the course Jev profile |
| `../../tests/course_study/` | offline regression tests for the study code |

## Reproduce

Paid generation needs explicit batch authorization and provider keys; it is not needed to check
the reported numbers. The archived inputs (frozen evidence, reports, blind key, judge outputs) are
distributed separately with the course submission, not in Git.

```bash
uv sync --all-extras
uv run pytest -q tests/course_study            # offline; no provider calls
uv run python -m experiments.course_study.eval.validate_judge \
  --outputs "$JUDGE_OUTPUTS" --blind-key "$BLIND_KEY"
uv run python -m experiments.course_study.eval.aggregate \
  --blind-key "$BLIND_KEY" --judge-outputs "$JUDGE_OUTPUTS" --out "$OUT_DIR"
```

`aggregate` rebuilds the result tables from the archived judgments without new model calls.
The as-run code state of the core batch is tagged `course-study-as-run`; this folder is the same
code reorganized for the merge into `main`.

L0 citation checks before 2026-12-22 could count numeric anchors of Insights still bound to a
pre-supplement catalog as invalid citations; they now resolve through each Insight's bound catalog.
