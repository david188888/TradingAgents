# TradingAgents Working Guide

This file is the operational entry point for contributors and coding agents.
Read [README.md](README.md) ([English](README.en.md)) for product orientation, [ARCHITECTURE.md](ARCHITECTURE.md)
for the current system map, and [docs/README.md](docs/README.md) for detailed
references.

## Reading And Documentation Ownership

Start here, then read the scoped `AGENTS.md` for the files being changed.
Use the architecture and documentation index to find the owning contract and
inspect its canonical code before changing behavior. CLI and Web research use only `evidence_v1` / `evidence-production-v9`; older workflow implementations are retired.
When removing retired paths, trace shared code through the current collector, capability gateway,
and saved V9 run consumers. Keep the regression tests for those contracts.

- `README.md` is the concise Chinese product overview; `README.en.md` is its
  English counterpart and the package long description. Keep their structure,
  capabilities and limitations aligned. `README.zh-CN.md` preserves the old link.
- Keep the README focused on purpose, architecture, Agent design, highlights,
  startup and major limitations. Detailed budgets, versioned workflow rules,
  endpoint errors and recovery belong in the indexed operations/contracts docs.
- `ARCHITECTURE.md` owns the current module map; this file and scoped guides own
  contribution rules. Plans and dated reviews retain their writing-time facts.
- Keep four core reading surfaces: the README pair, architecture, Web operations,
  and CONTRIBUTING. `docs/README.md` is short navigation; focused references own
  important technical boundaries. Link to the owner rather than repeat it.
  Routine changes need no new plan/review narrative in the repository; retain
  only durable decisions or material evidence. Existing history stays archived.

## Repository Map

- `cli/`: Typer commands and interactive terminal adapter.
- `tradingagents/`: Python package. See [tradingagents/AGENTS.md](tradingagents/AGENTS.md).
- `tradingagents/skills/`: fork-local reference research-methodology library (Markdown
  skills). Not upstream content; V9 research does not load it, and Markdown edits or presets
  must not change role selection.
- `frontend/`: React workbench source. See [frontend/AGENTS.md](frontend/AGENTS.md).
- `tradingagents/web/static/`: generated SPA assets served by the Python package.
- `tests/`, frontend test files, and `frontend/e2e/`: tracked contributor tests
  available in fresh clones. They run locally and are not required to use the
  installed Web product.
- `experiments/course_study/`: the course A/B/C review-policy study (runners and offline
  evaluation; tests in `tests/course_study/`). Product code must not import it; its fixed Jev
  profile and frozen-input fork live in `tradingagents/experiments/`. Paid batch runs need explicit authorization.
- `experiments/replay/`: frozen-input replay of product policy variants (tests in `tests/replay/`).
  Dry run by default; `--execute` makes paid model calls and needs explicit authorization.
- `docs/`: focused operational references, plans, and reviews. Plans and reviews are not
  current-state architecture sources.

## Setup And Commands

Python 3.10 or newer is required. The environment is managed by uv and lives in
`.venv` at the repository root; do not create a Conda environment. A contributor
install with all optional dependencies and development tooling is:

```bash
uv sync --all-extras
```

Run anything in the project environment with `uv run` (for example
`uv run pytest -q` or `uv run tradingagents web`). `uv sync` also installs the
pinned interpreter (see `.python-version`).

Choose validation by change scope using the matrix in
[CONTRIBUTING.md](CONTRIBUTING.md#scoped-validation). Local changes default to
focused checks; full pytest, all frontend tests and all E2E tests are not a
routine checklist. Documentation-only changes need documentation and diff checks.
Lint changed Python files, including tests, and select relevant test paths.
Frontend source changes require one build, which includes TypeScript checks;
install dependencies only for first setup, dependency changes or a broken install.

Reuse passing checks while their relevant code, tests, configuration, dependencies
and environment remain unchanged. Commit, push and PR creation do not by themselves
require rerunning them. Broaden regression for shared behavior or version releases;
run E2E only for affected complete browser flows. Add or adjust tests for meaningful
behavior or regression gaps, rather than adding tests for every small optimization.

Live model/provider checks require explicit authorization. The real DeepSeek
integration test also requires `TRADINGAGENTS_RUN_LIVE_TESTS=1` and a real key,
and the Jev test is selected by the `live` marker with `OPENROUTER_API_KEY` set.
Marker selection alone does not guarantee offline execution; report the actual
scope and exclusions.

For first-time end-to-end setup, install Playwright Chromium from `frontend/`
with `npx playwright install chromium`, and build the SPA before running tests.
The fixture server launches `python`, which the uv setup does not put on `PATH`;
export `TRADINGAGENTS_E2E_PYTHON=$PWD/.venv/bin/python`. See
[scoped validation](CONTRIBUTING.md#scoped-validation).

The maintained entries are `tradingagents web --port 8765 --open` and
`tradingagents analyze --ticker 002130`. Both use the V9 Insight runner. The Web
workbench is loopback-only; it binds to `127.0.0.1`.

## Change Routing

| Change | Read and update as needed |
| --- | --- |
| Public Python request, result, artifact, or runtime contract | `tradingagents/execution/models.py`, `tradingagents/agents/schemas/`, `tradingagents/runtime/`, consumers and projections |
| Graph roles, routing, or evidence sequence | `tradingagents/graph/`, `tradingagents/agents/`, `ARCHITECTURE.md` |
| V9 decision verification, Challenge routing, or verification settings | `tradingagents/graph/insight_research.py` (`jev_verify`), `tradingagents/execution/insight_model.py`, `tradingagents/llm_clients/decisions_client.py`, `tradingagents/web/schemas.py`, `cli/config.py`, [Decision verification and Challenge](docs/operations/evidence-research.md#decision-verification-and-challenge) |
| Vendor capability or A-share source behavior | `tradingagents/dataflows/`, `tradingagents/execution/capability_gateway.py`, [A-share data capabilities](docs/operations/a-share-data-capabilities.md) |
| Reference research methodology skills | `tradingagents/skills/library/` (not loaded by V9); keep threshold heuristics labeled advisory |
| Web API, SSE, persistence, or Reader/Audit projection | `tradingagents/web/`, `frontend/src/api/contracts.ts`, relevant frontend consumers |
| React/TypeScript source | `frontend/AGENTS.md`; rebuild generated assets |
| Runtime, configuration, CLI, or workflow behavior | Indexed operations/contracts docs and `ARCHITECTURE.md`; update both READMEs when the product overview changes |

Code schemas and validation are authoritative for machine contracts. Markdown
documents intent, ownership, compatibility, and navigation; do not duplicate
large schema definitions in prose.

## Code Simplicity Rules

1. 防过度防御：几乎不会发生的边界或并发问题，讲清概率并经用户确认后再加；严禁为“理论上更稳”私自膨胀代码。
2. 入口单次校验：外部数据只在边界校验一次，内部靠类型系统流转，禁止层层重复判断。
3. 拒绝提前抽象：单次使用的逻辑就近内联，不随意提前拆分无意义的 helper。
4. 控制复杂度：非必要不用 try/catch，能单函数清晰搞定的别硬拆。

## Local Boundaries

- Put credentials only in ignored local configuration such as `.env`,
  `.env.enterprise`, and `tradingagents.local.json`. Never commit values,
  copies, logs, fixtures, or documentation examples containing secrets.
- Default user data is outside this checkout under `~/.tradingagents/`.
  Treat caches, reports, run records, checkpoints, and local presets as user
  data; do not delete or rewrite them during routine development.
- `frontend/src/` is source. After changing it, run
  `npm --prefix frontend run build` and include the resulting tracked changes
  under `tradingagents/web/static/` in the same change.

## Finish Checklist

- When the user authorizes Git publication (commit/push or PR creation), default
  to branch → PR → merge after applicable local checks and required GitHub checks
  and reviews pass. No separate merge confirmation is needed. Stop for material
  scope uncertainty, conflicts, failed/pending checks or missing required review;
  never bypass protections. Preserve unrelated work and user data.

- Scope changes to the owning layer; retain existing uncommitted work.
- Start contract changes from their canonical Python or TypeScript schema and
  update every affected adapter, projection, and consumer.
- Keep CLI and Web research and evaluation capabilities aligned when changing
  inputs, configuration, execution, or published research. Check both adapters
  and run `tests/test_cli_web_parity.py` when those contracts change; interface
  and run-management features need not be identical.
- Apply the [scoped validation matrix](CONTRIBUTING.md#scoped-validation).
  Reuse applicable passing results; do not repeat covered subsets after a
  broader passing run. Keep the existing Ruff pre-commit gate.
- Rebuild `tradingagents/web/static/` after frontend source changes.
- Update the current-state documentation surface when behavior, configuration,
  contract ownership, or operational workflow changed.
- Inspect `git diff --check` and `git status --short`; do not remove unrelated
  changes, local data, or generated assets belonging to another change.
