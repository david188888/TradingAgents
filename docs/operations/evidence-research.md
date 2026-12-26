# Web research: use and recovery

Status: Current

This is the operating guide for the maintained local A-share Web workbench.
For module ownership read [architecture](../../ARCHITECTURE.md); for machine boundaries read the
[research contract](../contracts/research-record.md). Historical plans are not setup instructions.

## Start Web research

Requires Python 3.10+. Dependencies live in the repository `.venv` and are managed by `uv`:

```bash
uv sync --all-extras
cp .env.example .env  # First setup only; preserve an existing local file.
uv run tradingagents web --port 8765 --open
```

See the [README](../../README.md#快速开始) for a clean clone.
The server binds only to `127.0.0.1` and includes its SPA; Node.js is not needed at runtime.
Run one server per run-store directory. Changes to environment configuration require a restart.

## Model settings

Keep credentials in the ignored `.env`, never in reports or committed examples.
The launcher loads repository `.env` with override, then `.env.enterprise` as fallback;
direct package launches use their working directory and preserve exported environment values.
The Web server does not load the CLI's `tradingagents.local.json`.

| Purpose | Configuration |
| --- | --- |
| Research model | Select provider plus specialist/challenge and synthesis models in the workbench. API providers need their own key. Defaults are DeepSeek `deepseek-flash` for both tiers. Tencent Hunyuan (`hunyuan`, TokenHub endpoint, `HUNYUAN_API_KEY`) offers `hy4-preview`, uses JSON Schema output and keeps the model's default `high` reasoning; it accepts no stage effort. Xiaomi MiMo (`mimo`) uses the Anthropic protocol with `MIMO_API_KEY` and an optional `MIMO_BASE_URL`. Azure OpenAI (`azure`) requires `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_ENDPOINT` and `OPENAI_API_VERSION`; the model name selects the deployment. |
| Stage models (optional) | The collapsed **分阶段模型（高级）** panel overrides provider, model and effort for the operating, event, and valuation-and-market specialists, challenge and synthesis. Unset rows inherit the two tiers; each response follows its specialist. Every selected provider needs its key; ChatGPT stages share the signed-in account. |
| ChatGPT research | Choose ChatGPT subscription and complete official sign-in; use the returned account catalog. See [account setup](chatgpt-subscription.md). |
| Search, independently of research model | `DEEPSEEK_API_KEY` for Search/Fetch and `TAVILY_API_KEY` or comma-separated `TAVILY_API_KEYS` for Search/Extract. ChatGPT login supplies neither. |
| Optional data access | Tushare token/entitlement can supply fallback data and valuation history; public default sources remain independent. See [data capabilities](a-share-data-capabilities.md). |
| Disable new research | `TRADINGAGENTS_EVIDENCE_ENABLED=false`; saved reads and compatible recovery remain available. |

### Alibaba Cloud Model Studio

Set `BAILIAN_API_KEY` in the ignored `.env` to an ordinary Model Studio key from China (Beijing),
then restart Web and select **阿里云百炼** (`bailian`) under **模型与账户**. Both
`deepseek-v4.1-flash-1017` and `kimi-k3.1-pro` are available in either model tier and in stage overrides.
When you select this provider, DeepSeek Flash is the initial specialist and challenge model, and Kimi Pro
is the initial synthesis model. Calls use the [Beijing DashScope endpoint](https://docs.bailian.console.aliyun.com/zh/model-studio/base-url)
and [Chat Completions JSON Object output](https://docs.bailian.console.aliyun.com/zh/model-studio/qwen-structured-output).
The models use Bailian's default thinking settings.

The CLI reads the same `.env` key or `api_keys.BAILIAN_API_KEY` from its ignored local JSON. To use
the two catalog defaults, run:

```bash
tradingagents analyze --ticker 002130 --provider bailian
```

### Decision verification and Challenge

New Web and CLI studies leave decision verification off unless it is explicitly enabled, whether or not
`OPENROUTER_API_KEY` is configured. Saved runs resume with the setting frozen when they started.
The primary model is `perplexity/pplx-decider-flash-v1.3:free`. For each Insight, a failed or rate-limited
call tries `typesafe/jev-1.14` once if the run has budget left. Jev is billed by usage. Choosing Jev as
the primary reverses the order. If verification cannot complete, the run fails before Challenge or
synthesis. Recorded usage and failure diagnostics stay in the run record. Runs without verification
use the Challenge-only path.
Explicit enablement without the key is rejected. In Web, the model setup for single and batch runs shows
both the verification toggle and the possible usage charge before submission. See [CLI local settings](cli-research.md#decision-verification)
for the equivalent controls. If verification fails, previously saved specialist Insights stay readable in their own stages.

The verifier scores accepted Insights for evidence sufficiency, reasoning soundness and conflicts.
An Insight bypasses Challenge when both support scores reach 0.85, no conflict score reaches 0.85,
and every card received a conflict check. New runs cap each request at 128 questions, with up to 126 conflict
checks. When the catalog exceeds that cap, the verifier prioritizes cited and related cards and sends
the Insight to Challenge. A support score of 0.15 or below or a flagged conflict marks high risk.
These thresholds control routing and remain uncalibrated.

Studies can instead freeze a qualification gate into run identity: a profile in `tradingagents/research/jev_gate.py`
pinned by `jev_study_profile_sha256`, or the fixed [course study](../../experiments/course_study/README.md) profile.
Under a gate, only the qualified profile for the returned model snapshot can authorize bypass, with its own
`support_min` and `conflict_max`; unqualified responses are kept for offline evaluation and their targets
receive ordinary Challenge. No product profile is qualified in this checkout. See the
[offline acceptance procedure](../../experiments/course_study/eval/README.md#jev-model-qualification).
Challenge uses the Insight's cited evidence, any flagged conflict, and up to four lexically related saved
evidence cards. Challenge and replies can cite only the evidence and numeric anchors supplied for
their target. Existing checkpoints retain their saved policy.
See the [Decisions API guide](../openrouter-decisions-agent-guide.md) for the API contract.

### Model behavior

Missing search credentials degrade coverage rather than disable available dedicated sources.
Set `TRADINGAGENTS_EVIDENCE_SEARCH_ENABLED=false` before starting the server to disable independent
Search/Fetch for new runs. Research-model calls and dedicated data sources remain available.
Programmatic callers can set `effective_config.evidence_search_enabled`; there is no Web UI selector.
Compatible resume retains the saved switch and budgets.

DeepSeek defaults to enabled thinking/high effort. Environment controls include
`TRADINGAGENTS_DEEPSEEK_THINKING`, `TRADINGAGENTS_DEEPSEEK_REASONING_EFFORT`,
`TRADINGAGENTS_OPENAI_REASONING_EFFORT` and optional `TRADINGAGENTS_LLM_MAX_TOKENS`.
ChatGPT effort support is model-dependent; its output-cap omission is intentional. Google maps the
shared output cap to `max_output_tokens`, and Azure forwards `max_tokens`; provider-side acceptance
and enforcement depend on the selected model. A stage `effort` replaces the former task-effort mapping and lands on the
selected provider's own setting; providers without one reject it. A failed research-generation call follows its existing stage rules.
For supported DeepSeek and Bailian model IDs, the advanced stage row also offers inherited, enabled,
and disabled thinking. In CLI JSON, omit `llm.stage_models.<stage>.thinking` to inherit, or set it to
`"enabled"` or `"disabled"`. A disabled row cannot specify a stage effort, and its author reply inherits
that row's model and thinking setting. [stage_models.py](../../tradingagents/llm_clients/stage_models.py) owns stage keys, resolution and
valid efforts; runs freeze the resolved policy for resume and the audit configuration view.

`insight-handoff-v3` uses provider-managed implicit caching for Bailian; it sends
no explicit cache marker. For the Bailian Flash snapshot, low-complexity repair
and report explanation default to non-thinking unless explicitly routed. Kimi
Challenge retains its configured thinking. Default output caps range from 4,096
(repair/explanation) to 24,576 (operating quality) for the supported Bailian
routes; explicit stage `max_tokens` overrides that stage's default. On these
thinking routes the cap also covers the reasoning chain, which 百炼 bills as
output from the same limit, so a ceiling sized for the visible JSON alone
truncates a real evidence set. Effort overrides remain provider-specific;
undocumented effort levels are not assumed to work. A cap controls generation
length, not latency or JSON completeness; a length-limited reply is recorded as
`output_limit` with its billed tokens and the stage is not resent, because the
same request would truncate again. The
[opt-in v4 experiment](../contracts/research-record.md) does not change this
default.

Fresh V9 research sends strict structured output on SIWC/OpenAI and JSON mode on the existing
DeepSeek Chat Completions route. Canonical evidence and numeric checks still apply; only V9 requests are supported. A successful small schema probe is separate from complete real-model
research acceptance. See the [output contract](../contracts/research-record.md) for boundaries.

## Create a study

1. Enter a supported A-share code or a company name that resolves to one instrument.
2. Choose model/account configuration and output language, then start research. The server uses the
   current Asia/Shanghai date; there is no date selector.
3. Optionally supply a supplementary focus, trimmed to 400 Unicode code points. The independent
   company baseline excludes this text; a saved-evidence response follows it and cannot rewrite it.

New studies assess company investment attractiveness through operations, valuation, events and market
risk. They use `evidence_v1` / V9 and publish an independent Insight record. There are no native analyst,
debate-depth, preset or horizon selectors. Requests containing retired profiles, modes or scheduling
fields return 422. Reading, retrying or resuming an unsupported saved workflow returns 409
`unsupported_research_version`; its files remain untouched.

API clients use `POST /api/runs`; [RunCreateRequest](../../tradingagents/web/schemas.py) is the request
source. Omit `analysis_date` for current research. Explicit dates remain accepted for compatible API
callers; saved runs keep their original cutoff. Omit legacy scheduling overrides. A date is not proof that today's source values
were available on that historical date: unarchived profiles, quotes or factor vintages may be unavailable.

## Batch research

A batch accepts 1–8 companies with shared current cutoff, focus, provider/models and language. Every child is an
independent durable run. Single/batch jobs share a FIFO scheduler; global concurrency defaults to 3
and may be 1, 2 or 3. Lowering it does not interrupt admitted work.

Failures stay isolated and are not automatically retried. Batch cancellation cooperatively cancels
active children and marks queued children cancelled. Deleting a terminal batch preserves its runs.
Completion notifications require browser permission and an available browser; cancellation alone
produces no single-run completion notice. Queued work survives reload/startup recovery.

## Evidence and workflow

Dedicated APIs come first for identity and quantitative inputs; bounded dual search provides context
and attempts missing fields. Qualified sources feed isolated specialists and bounded supplementary
collection. [Verification and Challenge](#decision-verification-and-challenge) route accepted Insights
before synthesis. Source availability is distinct from fact qualification. Reposts do not create
independent confirmation. Titles and snippets do not prove delivery.

Each specialist sees its own evidence view. Since the frozen `specialist_evidence_policy`
`valuation-to-market-v1`, the valuation snapshot and history, dated institution forecasts and peer
valuation facts, with their numeric anchors, go to the valuation-and-market specialist (role ID
`market_context`); the operating specialist keeps financial and operating evidence only. The valuation
percentile and reference-range anchors also depend on the earnings-base financial statement, so that
source's facts appear in both views. The valuation-history and consensus-EPS cards become market-only.
Runs saved without the key resume with valuation evidence and these cards in the operating view.

Fresh studies present all qualified fact cards and selected exact saved-source passages. Models return
four-field Insights plus optional outer `search_requests` and `capability_requests`. The host resolves
references and renders numbers. [V9 semantics](../contracts/research-record.md#insight-first-v9) describes
how references keep their meaning across stages and how failed drafts are repaired. News questions use
`search_requests` on the dual-search path. Structured capability cards are short, role-filtered and
routed to a-stock-data-aligned adapters. The
requestable set now also includes bounded valuation history and today's THS northbound aggregate; the Wind risk-metrics card is
hidden until wind-mcp-skill 4.x offers a risk-metrics tool; financial-detail and peer-context stay prefetch-only. Each
supplement round runs capability calls before web questions with separate budgets; capability work still
runs when web search is disabled. At most three rounds apply; new gaps from reanalysis consume remaining
rounds instead of resetting the budget. Changed evidence requires affected roles to reanalyse.

Capability calls are reviewable from the saved run: accepted requests (card id, query, gap reason) are
frozen in the research journal as `insight.capability_requests.<role>[.supplement_<round>]`, each
executed round's admitted increment under the `insight.capability.round.<round>` result key, and each
dispatch is a `supplement_capabilities` budget attempt whose stage names the role and card. Rejections,
empty results and card/role limits remain typed `capability_*` codes in the saved report gaps; none of
them proves the event did not happen. The Audit Center capabilities section lists each gateway batch
with its admitted/empty/budget/failure state, reason codes, providers and saved result id, in addition
to the older source-degradation summaries.
A review may explicitly find no effective counterevidence; missing or failed review remains visible.
The latter does not prove the Insight correct. See [V9 semantics](../contracts/research-record.md#insight-first-v9).

Sources retain identity, dates, units and coverage. SZSE's full-month calendar is authoritative for all
A-share exchanges; Tencent index dates and TDX witness gaps/disputes, with Tushare as last fallback.
Missing bars are not automatically holidays. See [source rules](a-share-data-capabilities.md).

## Read a result

| Display/state | Meaning |
| --- | --- |
| Running stage output | A qualified saved proposal; it may be revised and is not a final report. |
| `completed` | Execution/publication finished; it does not prove complete evidence or correct judgement. |
| Reader `insight_ready` | The saved V9 Insight report is readable. |
| Insight `pending` / `excluded` | Unsupported, withdrawn or superseded work remains visible but cannot support the overall judgement. |
| No overall rating / 部分完成 | Overall synthesis was unavailable or its references/quantities failed checks; valid independent Insights remain. The run status stays `completed`, but the history list, report page and Audit Center show it as partial rather than complete. History can mark this only for runs completed after `synthesis_available` was recorded. |
| 综合中有 N 个无效引用编号已移除 | Synthesis cited codes outside the saved Insights; they were removed and the remaining `[I]` citations passed checks. |

While a study runs, use **证据冻结** to check the shared inputs and **专项 Insight** to read qualified saved proposals.
**核验与质疑** shows review progress. For terminal runs, **研究检查与审计** opens execution detail.
Once the report is published, start with the overall stance, its limits and conditions that would
change it. Use the bound evidence panel to check source text, dates and units.

Native Reader, evidence expansion and Markdown use saved content, without new research calls.
The optional focus is separate. Web automatically schedules an independent plain-language explanation
job after report completion; explanation coverage is not an acceptance gate. A failed explanation leaves
professional text available. GET reads saved explanations; POST to the explanation endpoint explicitly
starts or retries an eligible job without changing the baseline report.

New explanation jobs freeze `target_policy = current-insights-v1`: they cover accepted Insights, then the
focus response, then pending Insights, and never withdrawn or superseded ones. Jobs saved without the key
keep their original record-order selection when read or when a batched job resumes; retrying a failed
default job creates a new job with the current selection.
Default V9 explanation jobs select at most 32 Insight targets within a 32,000-character target budget
and run for up to five minutes. The request asks for every target in everyday language: the
finding first, needed terms explained in brackets, limitations kept and quantities in qualitative wording.
It uses the provider's structured output (ChatGPT strict JSON Schema, DeepSeek/Bailian JSON mode); saved prose is still checked afterwards for length, references and literal quantities. Each
returned entry is accepted or rejected on its own. One repair asks again only for rejected or missing
targets and names each target's validation code (such as `numeric_literal_unbound` or
`explanation_not_returned`), never the rejected text. Accepted entries survive a failed repair as a
partial result. On DeepSeek this request disables thinking and caps output at 8,192 tokens unless
`stage_models.report_explanation` sets its own thinking, effort or `max_tokens`; ChatGPT receives no
output cap. Each attempt saves only counts: returned entries and rejections by code. Existing V9 runs marked
`evidence-packets-v1` use the batched policy: up to 16 targets per batch, 24 requests and five minutes
overall, with one missing-item repair per batch. Batched retry retains its original deadline, request
history and accepted entries; it does not reset exhausted limits. Earlier workflow records are unsupported.
Technical diagnostics are for execution failures, not a quality score.

## Budget, cancellation and recovery

A new study defaults to a 900-second active deadline excluding scheduler queue time; saved requests
without a frozen value keep 300 seconds. An expired deadline fails the run as a timeout, not a user
cancellation. Search, HTTP, review and
model pools have independent ceilings; see [shared limits](../contracts/research-record.md#search-and-execution-limits).
Missing usage remains unknown; authorization counts are not confirmed charges.

- Interrupted runs can resume the same ID when their saved execution policy still matches.
  [Resume compatibility](../contracts/research-record.md#budgets-and-durable-execution) covers policy
  changes that require starting a new study.
- Failed/cancelled runs need a new study or an allowed retry; retry creates a new run rather than
  rewriting the old report. Only supported V9 runs are eligible for retry or resume.
- A dispatched request without a saved outcome remains spent and is not automatically repeated.
- Cancellation before publication authorization prevents publication; after authorization, a late
  cancellation is rejected so the committed candidate can finish publication.

The history sidebar includes queued studies and can load older pages. Resuming the selected run
refreshes its view and event stream; temporary disconnects retry within a bounded budget. Active
batch members cannot be deleted individually. A second Web launcher cannot own the same run store.
Open the workbench through its loopback address; foreign Host/Origin requests are rejected.

## Saved data and troubleshooting

Runs live under `~/.tradingagents/web/runs/`; the stored report is `reports/complete_report.md`.
Credentials live separately. Do not clear run directories to resolve model or source errors.
For safe diagnostics and offline reconstruction use [observability/replay](observability-replay.md).
Only V9 runs are supported. Earlier workflow execution, reading and recovery have been removed; old files stay on disk without conversion. CLI uses the same runner; see [terminal operations](cli-research.md).

<a id="official-document-admission"></a>
<a id="explicit-development-capture"></a>
