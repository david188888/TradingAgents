# TradingAgents Working Guide

Read the closest scoped `AGENTS.md` before editing. Use [README.md](README.md) / [README.en.md](README.en.md) for product orientation, [ARCHITECTURE.md](ARCHITECTURE.md) for current ownership and [docs/README.md](docs/README.md) for contracts and operations. Current CLI and Web use only `evidence_v1` / `evidence-production-v9`; plans and dated reviews are not current architecture.

## Repository map

- `cli/`: Typer and terminal lifecycle. `tradingagents/`: Python runtime, graph, research, providers, run store and Web API; see [tradingagents/AGENTS.md](tradingagents/AGENTS.md).
- `frontend/`: React workbench; see [frontend/AGENTS.md](frontend/AGENTS.md). `tradingagents/web/static/` serves the built SPA. Frontend changes require `npm --prefix frontend run build` and the corresponding tracked static updates.
- `tests/` and `frontend/e2e/` are contributor tests. `docs/` holds public documentation; keep the README pair aligned and update the owning operations or contract docs rather than duplicating them.
- `tradingagents/skills/` is a fork-local reference library, not a V9 runtime input. Do not change role selection via Markdown or presets.

## Development

Use Python ≥3.10 with uv. In a local worktree, prefer the existing project `.venv` and verify imports resolve to this checkout. Dependencies and targeted commands are in [CONTRIBUTING.md](CONTRIBUTING.md#scoped-validation). Routine checks: Ruff on touched Python and relevant offline pytest; widen regression for shared behavior. Use `tradingagents analyze --ticker 002130` and `tradingagents web --port 8765 --open` for maintained adapters; Web is loopback-only.

Start with the canonical schema and inspect consumers before changing shared contracts. Keep CLI/Web behavior aligned and run `tests/test_cli_web_parity.py` for shared execution/config/report changes. Retain regressions for current collector, capabilities and saved V9 consumers. Don't pay for live models, research data or search without explicit authorization for that run. A configuration check or `pytest` marker alone does not establish offline execution.

Keep implementation simple: validate external data once at the boundary, use typed internal data, avoid speculative edge cases, premature helpers and unnecessary exception handling. Read the [local contribution and validation guide](file:///Users/david/.proma/agent-workspaces/nlp-project/memory/tradingagents-contribution-guide.md) for scoped details.

## Local data and publication

- Keep credentials in ignored local configuration; never expose them in git, artifacts, logs or examples. Preserve `~/.tradingagents/` and unrelated worktree edits. Store experiment records outside the code checkout and retain failed attempts for reuse/audit.
- Inspect `git diff --check` and `git status --short`. Keep Ruff pre-commit. Publish only with user authorization; use branch → PR → merge after local and GitHub checks/reviews pass. Stop on scope uncertainty, conflict or missing checks/review. Don't bypass protections or force-push.

<!-- proma:memory:start -->
## 记忆维护

- [全局用户画像](file:///Users/david/.proma/memory/user_profile.md) 仅记录已确认、跨项目稳定的事实和偏好。
- [项目记忆索引](file:///Users/david/.proma/agent-workspaces/nlp-project/memory/MEMORY.md) 路由至按需专题；模块细节及历史证据下沉至主题。新主题、改名和归档同步索引，以证据复核和修正，不把过时事实作为现状。
<!-- proma:memory:end -->
