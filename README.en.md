[简体中文](README.md) | English

# TradingAgents

A local multi-agent research workbench for China A-shares, derived from [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents). It turns company profiles, disclosures, financials and prices into reviewable research records, helping researchers identify **key evidence, the main doubts and what to verify next**.

New studies use one company investment research workflow, combining operations, current valuation, events and market risk into a stance, reasons, counterevidence and change conditions. Web supports batch company research; CLI and Web share the V9 Insight runner. The system does not generate orders or target positions, or provide investment advice.

[![Watch the 25-second TradingAgents demo](https://david188888.github.io/images/tradingagents-demo-poster-20261213.jpg)](https://david188888.github.io/videos/tradingagents-demo-20261213.mp4)

25-second demo with English narration and captions, showing a real 002130.SZ V9 study run in the Web workbench on `2026-12-13` (ChatGPT subscription models, Decider Flash decision verification enabled). Click the poster to play.

## Project highlights

- **A-share evidence chain and verifiable numbers**: identity and quantitative data come from dedicated public interfaces first, and the trading calendar is checked against the official month grid, then index dates with TDX witnesses, with Tushare as the last fallback; every fact keeps its source, timestamp and coverage limits. Models only pick short evidence references and numeric tokens, code resolves the references and renders values with subject, units, period and provenance, and unbound quantities cannot pass admission. See [A-share data capabilities](docs/operations/a-share-data-capabilities.md) and the [research contract](docs/contracts/research-record.md#insight-first-v9).
- **Isolated multi-agent V9 research with staged model routing**: operating, event, and valuation-and-market specialists propose independently without reading each other's drafts, Insights that need challenge go through at most one critique/reply round, and synthesis weighs evidence against counterevidence. Specialists, challenge and synthesis can each use a different provider, model and reasoning effort, so no single model owns the view; beyond the default DeepSeek and ChatGPT subscription, it supports OpenAI, Anthropic, Google, xAI, Alibaba Cloud Model Studio, Qwen, Zhipu, MiniMax, Tencent Hunyuan, Xiaomi MiMo, OpenRouter, Azure and Ollama.
- **Bounded supplements: structured capability catalog plus dual web search**: specialists with an explicit gap can request catalog cards — CNINFO disclosure search, shareholder counts, IR Q&A, valuation history, northbound flows, top-list records, holder changes, and consensus samples. That path is independent of the web-search switch, and failed or rejected calls stay as typed gaps. News, industry, policy and competitor material come from DeepSeek/Tavily dual search. Supplements carry round and call budgets, and only affected specialists reopen after qualified results. See the [dual-search contract](docs/contracts/dual-search-research.md).
- **Decision verification and traceable reading**: off by default for new studies; once enabled with `OPENROUTER_API_KEY` configured, Perplexity Decider Flash checks evidence, reasoning and conflicts, with ordered primary/fallback models and clear Insights skipping challenge; a run does not reach synthesis when verification cannot complete. Web Reader, Audit Center, independent plain-language explanations and Markdown share one saved record, qualified stage outputs are readable during the run, and reading neither refetches data nor invokes models. See [Web operations](docs/operations/evidence-research.md) and the [reading boundaries](docs/contracts/report-explanation.md).
- **Robust delivery and local boundaries**: basic facts and valid Insights are preserved independently, invalid items are repaired once without discarding valid siblings, insufficient synthesis support suppresses the rating, and gaps stay explicit. CLI and Web share one V9 runner, and Web supports batch company research and resume. The product stays local: Web binds only to `127.0.0.1`, run records live under `~/.tradingagents/`, and no orders or target positions are produced.

## Overall architecture and Agent design

```mermaid
flowchart LR
    A[Public data sources] --> B[Evidence admission and freezing]
    B --> C[Isolated specialist Insights<br/>operating · event · valuation and market]
    C --> D[Bounded supplements<br/>capability catalog · dual search]
    D -->|only affected specialists reopen| C
    C --> E[Decision verification<br/>Decider Flash / Jev]
    E -->|Insights needing challenge| F[Independent challenge and replies]
    F --> G[Synthesis and local persistence]
    G --> H[Web Reader · Audit · Markdown]
```

| Role / layer | Responsibility |
| --- | --- |
| Operating, event, and valuation-and-market specialist Agents | Produce four-field Insights from their own evidence views, without reading other specialists' drafts; valuation snapshot and history, institution forecasts and peer valuation belong to the valuation-and-market specialist. |
| Independent challenge Agent | Question judgements, evidence sufficiency and alternative explanations; record when no effective counterevidence was found. |
| Challenged specialist Agents | Reply once from bounded saved facts, maintaining, revising, withdrawing or admitting they cannot answer. |
| Synthesis Agent | Combine evidence, counterevidence and replies to judge evidential sufficiency, overall stance and limitations. |
| Code host | Control source admission and execution boundaries, compute numbers, resolve references, and preserve valid versions. |

Baseline research completes independently and is saved before an optional response to the user's focus; that response cannot rewrite baseline conclusions. Execution, recovery and module boundaries are detailed in the [architecture](ARCHITECTURE.md).

## Quick start

Requires Python 3.10+. Use an API key for your chosen model provider, or authorize ChatGPT subscription usage through official sign-in. The default model is DeepSeek V4.1 Flash (`deepseek-flash`).

```bash
git clone https://github.com/david188888/TradingAgents.git
cd TradingAgents
# The environment is managed by uv; uv sync installs Python 3.13.18 and every dependency.
uv sync --all-extras

cp .env.example .env
# Set DEEPSEEK_API_KEY in .env; configure TAVILY_API_KEY for dual search.
# The research model can also use ChatGPT subscription sign-in after startup.

uv run tradingagents web --port 8765 --open
```

`uv.lock` pins dependencies to official PyPI sources, avoiding mirror differences. V9 checks the trading calendar against TDX daily packages without the mootdx SDK. See [A-share data capabilities](docs/operations/a-share-data-capabilities.md) for existing-environment repair.

After subscription sign-in, model choices follow the account’s official catalog; permissions and limits are confirmed by the official service. See [ChatGPT subscription configuration](docs/operations/chatgpt-subscription.md).
Fresh ChatGPT studies support explicit reasoning-effort configuration while historical recovery preserves its original request semantics; token refresh uses per-account backoff for transient failures.

Web binds only to `127.0.0.1`, includes its frontend and needs no Node.js at runtime. Run records live under `~/.tradingagents/`. Keep credentials in ignored local configuration. Data entitlements and configuration are described in [.env.example](.env.example) and [Web operations](docs/operations/evidence-research.md).

## Terminal research

```bash
uv run tradingagents analyze --ticker 002130 --show
uv run tradingagents analyze --resume RUN_ID
```

The terminal uses the same V9 runner as Web, with a separately owned store at `~/.tradingagents/cli/runs/`. Use `--config` for local JSON, `--focus` for a follow-up question, and `--output report.md` for Markdown export. Use `--plan` for preflight, `--json` for non-interactive events, and `--citation-style numbered` for an optional numbered export. V9 always saves durable progress; debate-round and transaction-stage choices are removed. See [CLI operations](docs/operations/cli-research.md).

## Current limitations

- **Limited coverage**: public sources may be missing, rate-limited or unable to establish historical availability. Some historical valuation capabilities require Tushare credentials and entitlements. The trading calendar prioritizes the official SZSE month grid with index-date/TDX witnesses; Tushare is the last fallback.
- **Research quality needs evaluation**: completed runs may remain partial or unrated. Passing evidence checks does not establish economic causes or fair value, and improved predictive accuracy has not been demonstrated.
- **Current scope**: CLI and Web share V9 Insight A-share company research. Classic, catalyst and V1–V8 execution, reading and recovery are retired. Existing user data stays on disk without automatic conversion.

## Explore further

| Question | Documentation entry |
| --- | --- |
| Current goals, workflow, module ownership and extension points | [Architecture](ARCHITECTURE.md) |
| Creation, reading, model configuration and recovery | [Web operations](docs/operations/evidence-research.md) |
| Development setup, change routing and validation | [Contributing](CONTRIBUTING.md); Coding Agents also read [AGENTS.md](AGENTS.md) |
| Optional technical references and historical context | [Documentation index](docs/README.md) |
| Course research study (A/B/C review-policy comparison, separate from the product workflow) | [Study guide](experiments/course_study/README.md) |

Coding Agents should start with [AGENTS.md](AGENTS.md). Code, contracts and current-state docs define supported behavior; historical plans are not implementation evidence.


## Acknowledgments and license

Thanks to [TauricResearch](https://github.com/TauricResearch/TradingAgents) for the multi-agent foundation, [Simon Lin](https://github.com/simonlin1212/a-stock-data) for the A-share data reference, and the data-service and open-source maintainers. This fork develops the evidence research and local workbench design described above on that foundation. See [LICENSE](LICENSE).
