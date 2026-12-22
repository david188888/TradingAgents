# TradingAgents Architecture

Status: Current

TradingAgents is an A-share company-research application with CLI and loopback Web adapters. Both execute `evidence_v1` / `evidence-production-v9` and publish `insight-research-v1`. Its outputs are inspectable research, not orders or target positions. Classic multi/bear debate, catalyst execution and V1–V8 adapters are retired. Existing user files remain untouched; no automatic conversion is performed.

## Entry and execution

`tradingagents web --port 8765 --open` starts FastAPI and the bundled React SPA. `tradingagents analyze --ticker 002130` runs synchronously in the terminal. CLI preflight and JSONL are adapter features; numbered Markdown is an optional read-side projection. Adapters construct the same `AnalysisRequest` and invoke `NativeRunner`; execution stays independent of HTTP and terminal presentation.

```mermaid
flowchart LR
  CLI[Terminal adapter] --> E[NativeRunner]
  UI[React workbench] --> W[Web API and scheduler]
  W --> E
  E --> D[Qualified sources and frozen facts]
  D --> K[Isolated specialist Insights]
  K --> C[Bounded supplements<br/>capability catalog · dual search]
  C -->|only affected specialists reopen| K
  K --> V[Decision verification]
  V -->|Insights needing challenge| H[Challenge and author reply]
  V --> P[Synthesis and publication barrier]
  H --> P
  P --> S[Durable run store]
  S --> R[Insight Reader and Markdown]
```

Dedicated interfaces collect company and quantitative data; DeepSeek/Tavily add qualified context. Specialists may also request bounded structured supplements from a short capability catalog (official disclosures, shareholder counts, IR Q&A, consensus samples, market records, and bounded valuation history); the host routes a-stock-data-aligned adapters, qualifies results and reopens only affected specialties. Operating, event, and valuation-and-market specialists (role ID `market_context`) independently propose four-field Insights; since `valuation-to-market-v1` valuation, forecast and peer evidence belongs to the market specialist. Code resolves references, renders exact numbers, saves valid siblings, and bounds supplementary search plus capability calls. Decision verification screens accepted Insights before challenge and lets clear Insights bypass it. CLI and Web share the [verification defaults and failure policy](docs/operations/evidence-research.md#decision-verification-and-challenge). Challenge and the author reply use each target’s cited, conflicting, and related evidence before synthesis uses the effective saved Insights. Missing overall support suppresses the rating without discarding usable research. Optional focus follows the baseline and cannot change it. The [versioned Insight handoff contract](docs/contracts/research-record.md) owns model-facing cache layout, incremental supplements, and the conditions for Jev to bypass Challenge.

## Owners and boundaries

| Responsibility | Owner |
| --- | --- |
| Consumer-neutral request, execution and model dispatch | `execution/models.py`, `native_runner.py`, `insight_model.py`, per-stage routing in `llm_clients/stage_models.py` |
| V9 sequence, review, response, web/capability supplements and synthesis | `graph/insight_research.py`, `execution/insight_search.py`, `execution/insight_capability.py`, `execution/capability_gateway.py`, `research/insights.py` |
| Decision verification and targeted challenge | `graph/insight_research.py` (`jev_verify`), `research/jev_gate.py` (study qualification and routing), `execution/insight_model.py`, `llm_clients/decisions_client.py` |
| Public Insight report and reference/numeric validation | `agents/schemas/_insight.py`, `research/insight_report.py` |
| Source collection, routing and the model-facing capability catalog | `dataflows/search_sources.py`, `native_sources.py`, `minimum_sources.py`, `capability_catalog.py` |
| Source coverage, evidence admission and calculations | `dataflows/coverage.py`, `research/evidence_freeze.py`, `native_record.py`, `research/` |
| Append-only attempts, budgets, events and report publication | `runtime/`, `execution/budget.py`, `native_publication.py` |
| HTTP, scheduling and saved projections | `web/` |
| Terminal configuration, lifecycle and presentation | `cli/config.py`, `cli/research.py`, `cli/main.py` |
| Research experiments (not used by product runs) | `experiments/course_study/` (runners, offline evaluation), `experiments/replay/` (frozen-input replay of product variants), `tradingagents/experiments/` (frozen-input fork, course Jev profile) |
| Browser transport and presentation | `frontend/src/api/`, `state/`, `hooks/`, `components/` |

Dependency direction is adapters → execution/runtime → graph/research/dataflows/domain schemas. Provider I/O stays outside the graph. Native collection and the capability gateway own source selection. The collector passes captured sources and capability outcomes through an in-memory draft. V9 builds the saved `EvidenceRecord` from those inputs, then derives specialist views from its admitted facts. Source and numeric schema versions identify individual contracts.

## Persistence and publication

Web stores run data under `~/.tradingagents/web/runs/`; CLI uses `~/.tradingagents/cli/runs/`. Each adapter holds its store's cross-process writer lock. User data is never cleared during development.

Request identity and budgets freeze before dispatch. New runs store lightweight checkpoint indexes with run-scoped immutable data objects; existing inline checkpoints are read and resumed in their original format. Resume checks current V9 identity and replays saved valid results, including the saved evidence record when available. Unknown provider outcomes remain spent. A frozen report candidate and durable lifecycle authorization must precede committed publication. Cancellation and publication are serialized by the owning lifecycle lock. A publication failure cannot become completion.

Reader, stage views and Markdown expose saved qualified content. Reading never fetches new research or dispatches a model. Web schedules independent bounded explanation jobs after report completion; explicit retry uses a separate command. Their artifacts preserve baseline evidence and judgement. Completed, readable, evidence-complete and research-quality remain separate states; passing structural checks does not establish economic correctness.

Use [Web operations](docs/operations/evidence-research.md), [CLI operations](docs/operations/cli-research.md), [research contracts](docs/contracts/research-record.md) and [contributor guidance](CONTRIBUTING.md) for the owning details. Dated archived plans describe their writing-time state, not current support.

<a id="publication-and-projections"></a>
<a id="goal-and-reading-path"></a>
