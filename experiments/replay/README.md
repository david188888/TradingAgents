# Frozen-input product replay

Status: Current (evaluation tool; not part of the product workflow)

Replays the downstream of one frozen V9 parent under named product variants, so a policy change can
be compared on identical evidence and initial specialist Insights. Product code does not import this
folder; it reuses the fork in [`tradingagents/experiments/fork.py`](../../tradingagents/experiments/fork.py)
and the offline L0 checks in [`../course_study/eval/`](../course_study/eval/README.md).

## Fork boundary and parents

The fork starts after the initial specialist Insights: the children rerun only decision verification,
Challenge and responses, synthesis and the focus response. A parent must be a committed upstream freeze
(a V9 run created with `stop_after_initial_insights=true`). Ordinary Web/CLI runs save no freeze and are
rejected with `parent has no committed initial-insight freeze`.

A variant is a config overlay limited to the downstream review controls in `PRODUCT_VARIANT_FIELDS`
(`challenge_enabled`, `jev_verification_enabled`, `jev_model`, `jev_fallback_model`, the Jev thresholds
and `jev_candidate_limit`). The overlay passes the normal identity validation, is frozen into the child's
run identity, and is recorded in its `experiment_lineage`. Overlays that change evidence or specialist
behaviour, such as `insight_experiment`, are refused: they need an earlier fork boundary.

## Use

```bash
echo '{"baseline": {}, "no_challenge": {"challenge_enabled": false}}' > variants.json
uv run python -m experiments.replay.replay --parent-store /path/to/runs --parent-run RUN_ID \
  --variants variants.json --out /path/to/new-replay-dir            # dry run
```

The dry run validates the parent and every variant, writes nothing, and prints the planned logical model
calls per child and Audit Center stage as `[min, max]`. Provider retries, model fallbacks and internal
structured-output repairs are not included. Add `--execute` to dispatch models with the configured product
caller; this needs explicit authorization because it makes paid calls. `--repeats N` replays each variant
N times, and `--rates` adds a cost reference from an explicit rate scenario.

`--out` must be new or empty, outside `~/.tradingagents`, and separate from the parent store. The parent
is only read. An executed replay writes:

| Path | Contents |
| --- | --- |
| `runs/` | child runs (checkpoint, published report, `reports/complete_report.md`) |
| `reports/<variant>-r<repeat>.json` | each child's saved `InsightReport` |
| `replay_summary.json` | per child: status or error type, elapsed time, Audit Center usage by stage, Jev summary, L0 results, accepted and cited Insights, stance (`unrated` when none) |
| `replay_summary.md` | the comparison table and tokens by stage |
| `pack_registry.json` | input for [`pack_builder`](../course_study/eval/README.md#2-build-blind-packs) |

Usage counts only the child's downstream calls, using the Audit Center projection. A counter that no call
reported is `unknown`; a partly reported one shows how many calls reported it. Neither is counted as zero.
A failed child is recorded and the remaining variants still run.

`pack_builder` pairs only its own A/B/C/K/CC labels. Use those as variant names to build blind packs
directly; other names need a pairing rule there first.
