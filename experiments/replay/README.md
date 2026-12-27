# Frozen-input product replay

Status: Current (evaluation tool; not part of the product workflow)

Replays one saved V9 parent under named product variants, so a policy change can be compared on
identical input. Product code does not import this folder; it reuses the fork in
[`tradingagents/experiments/fork.py`](../../tradingagents/experiments/fork.py), the runner's resume
contract, and the offline L0 checks in [`../course_study/eval/`](../course_study/eval/README.md).
There are two fork boundaries, chosen with `--boundary`:

- `initial` (default): identical evidence and initial specialist Insights; only review stages rerun.
- `evidence`: identical evidence; specialists and everything after them rerun, by default without
  supplements.

## Initial-insight boundary

The fork starts after the initial specialist Insights: the children rerun only decision verification,
Challenge and responses, synthesis and the focus response. A parent must be a committed upstream freeze
(a V9 run created with `stop_after_initial_insights=true`). Ordinary Web/CLI runs save no freeze and are
rejected with `parent has no committed initial-insight freeze`.

A variant is a config overlay limited to the downstream review controls in `PRODUCT_VARIANT_FIELDS`
(`challenge_enabled`, `jev_verification_enabled`, `jev_model`, `jev_fallback_model`, the Jev thresholds
and `jev_candidate_limit`). The overlay passes the normal identity validation, is frozen into the child's
run identity, and is recorded in its `experiment_lineage`. Overlays that change evidence or specialist
behaviour, such as `insight_experiment`, are refused here; use the evidence boundary.

## Evidence boundary

Any saved product V9 run whose checkpoint holds its evidence record (`native_seed`) and a completed
specialist stage (a saved report or an initial-insight freeze) can be a parent; closed course runs cannot.
Each child checkpoint is written with the parent's evidence record under the child's run ID (the run ID
and the valuation and minimum-evidence hashes derived from it are recomputed; nothing else changes), and
the product runner then resumes it, so evidence collection never runs.

Variant overlays may use the initial-boundary fields plus `insight_experiment` (`compact`/`columnar`
selects `insight-handoff-v4`). The replay-only key `insight_repair_policy` shapes the child identity, not
its config: omitted keeps today's default `scoped-repair-v1`; `null` selects the legacy repair prompt
that checkpoints without the key resume with. The replay-only key `specialist_evidence_policy` works the
same way: omitted keeps `valuation-to-market-v1`; `null` keeps valuation evidence and cards with the
operating specialist, as checkpoints without the key resume. The replay-only key `insight_revision_policy` follows the same pattern: omitted keeps
`retain-accepted-repair-v1`; `null` supersedes a reopened specialty at once and leaves replies unrepaired. The replay-only key
`insight_prompt_policy` does too: omitted keeps `validator-aligned-prompts-v1`; `null` keeps the prompt wording
that checkpoints without the key resume with. The children inherit the parent's model
configuration, including Jev; set `jev_verification_enabled: false` to leave Jev out. The dry run lists
`identity_drift`: identity fields where today's code freezes something different from the parent.

### Supplements: off by default

Specialist supplement requests never reach a network or a vendor. `--supplements` chooses what happens
to them:

- `off` (default): every request is recorded as the typed gap `replay_supplement_disabled:web_search` or
  `replay_supplement_disabled:<card id>`; no cache lookup and no supplement review happen. An
  evidence-boundary replay is therefore a no-supplement comparison: it measures specialists and the
  review stages on the parent's initial evidence only. Supplement-related changes are not evaluated
  with this tool for now.
- `cached`: each request is matched exactly against the parent's saved results (below). Requests are
  model-generated and vary between runs, so few match (1 of 25 in the first live replay), and children
  of one parent may receive different supplements.

In `cached` mode a request without a match is recorded as the typed gap
`replay_supplement_unavailable:web_search` or `replay_supplement_unavailable:<card id>` and dispatched
nowhere. Served results are the parent's already admitted observations, so admission rules that depend
on the replay date do not reapply.

| Request | Cache key | Parent result served |
| --- | --- | --- |
| Web question | role + exact question text after trimming, i.e. the product's own `insight-gap.<sha256(role, question)>` | observations the parent admitted from that question's search hits, plus its URL rejections and the batch stop reasons |
| Capability card | role + card id + CNINFO title terms of `query` for `disclosure_search`; the query is ignored for other cards because their fetch ignores it | the gateway batch observations for that card, plus `capability_empty` / `capability_unavailable` gaps |

The parent's gateway batches are found by recomputing their identity from the saved capability requests.
Requests the parent never dispatched (card or role limit, budget) have no entry. When one parent batch
ran two `disclosure_search` queries, each announcement goes to the query whose title terms it contains;
a title matching both or neither is not served. Matching is exact: a paraphrased question, a different
disclosure keyword, or the same card requested by another role misses. A child can therefore receive
fewer supplements than the parent did; compare the hit and gap counts alongside quality.

A served supplement creates a new evidence snapshot, and numeric anchor IDs include the snapshot ID. As
in a product run, a role that is not re-reviewed keeps its Insights bound to its earlier catalog, while
the review catalog holds only the latest anchors. The L0 check resolves each Insight's citations through
its bound catalog ([`evaluation_catalog`](../course_study/eval/README.md#1-normalize-and-screen-one-report-l0)),
so those citations stay valid.

In both modes each child records its mode (`supplements`) and every request with `hit` true or false in
`replay_summary.json` (`supplement_replay`), in its checkpoint (`replay.web_search.round.<n>`,
`replay.capability.round.<n>`), and as hit and gap counts in `replay_summary.md`.

## Use

```bash
echo '{"baseline": {}, "no_challenge": {"challenge_enabled": false}}' > variants.json
uv run python -m experiments.replay.replay --parent-store /path/to/runs --parent-run RUN_ID \
  --variants variants.json --out /path/to/new-replay-dir            # dry run
```

For the evidence boundary add `--boundary evidence`; a T1.3/T1.5 baseline matrix is
`{"baseline": {"insight_repair_policy": null}, "v4_compact": {"insight_experiment": "compact",
"insight_repair_policy": null}, "scoped_repair": {}}`.

The dry run validates the parent and every variant, writes nothing, and prints the planned logical model
calls per child and Audit Center stage as `[min, max]`. For the evidence boundary it adds specialist,
repair and supplement-review calls (none with supplements off; with `cached` they are bounded by the
parent's cached results, and the number of cached supplement entries is listed); its downstream stages assume the parent's count of accepted
initial Insights, because that count is only known after the specialists rerun. Provider retries, model fallbacks and internal
structured-output repairs are not included. Add `--execute` to dispatch models with the configured product
caller; this needs explicit authorization because it makes paid calls. `--repeats N` replays each variant
N times, and `--rates` adds a cost reference from an explicit rate scenario.

`--out` must be outside `~/.tradingagents`, separate from the parent store, and new or empty; it may
already hold the `--variants` file in use unless that file has an output name listed below. An earlier
replay is never overwritten. The parent is only read. Child runs record the parent's model provider and
model names in `run.json`. An executed replay writes:

| Path | Contents |
| --- | --- |
| `runs/` | child runs (checkpoint, published report, `reports/complete_report.md`) |
| `reports/<variant>-r<repeat>.json` | each child's saved `InsightReport` |
| `replay_summary.json` | per child: status or error type, elapsed time, Audit Center usage by stage, Jev summary, L0 results, accepted and cited Insights, stance (`unrated` when none) |
| `replay_summary.md` | the comparison table and tokens by stage |
| `pack_registry.json` | input for [`pack_builder`](../course_study/eval/README.md#2-build-blind-packs) |

Usage counts only the child's own calls (downstream only for the initial boundary), using the Audit
Center projection. A counter that no call
reported is `unknown`; a partly reported one shows how many calls reported it. Neither is counted as zero.
A failed child is recorded and the remaining variants still run.

`pack_builder` pairs only its own A/B/C/K/CC labels. Use those as variant names to build blind packs
directly; other names need a pairing rule there first.
