# CLI company research

Status: Current

CLI and Web execute the same V9 Insight workflow. Only A-share common stocks and company research are supported. Older multi/bear debate, catalyst executors and V1–V8 reading/recovery are removed; user files are never migrated or deleted automatically.

```bash
# First setup: uv sync --all-extras
uv run tradingagents analyze --ticker 002130 --show
uv run tradingagents analyze --ticker 600519 --focus "经营现金流是否支持利润增长？" --output report.md
uv run tradingagents analyze --resume RUN_ID
```

The default cutoff is today's Asia/Shanghai date. `--date YYYY-MM-DD` explicitly sets the research cutoff; future dates are rejected, as in Web. `--provider`, `--quick-model`, `--deep-model` and `--language Chinese|English` override local JSON, which overrides environment-backed defaults. Selecting another provider selects that provider's catalog defaults when available; providers without catalog defaults require explicit model IDs.

`--config path.json` reads local credentials from `api_keys` into process environment only. See the root `tradingagents.config.example.json`. The `llm` object configures provider, model IDs, backend URL, optional `chatgpt_account_ref` and optional `stage_models`; `run` configures ticker/date/focus, language, thinking options, source configuration and search enablement. Old analysts/depth/trading configuration and ineffective `save_report`/`llm_max_retries` switches are rejected rather than silently ignored. Reports are always saved and V9 controls retries through durable attempt budgets. ChatGPT uses an already authorized local account reference from the Web account flow.

New CLI and Web studies use the same model admission rules. Providers with a restricted catalog accept the listed models for each tier; catalogs with a custom option accept an actual custom model ID rather than the placeholder `custom`. ChatGPT models must be available in the selected account. These checks do not replace the saved model configuration when resuming an existing run.

`llm.stage_models` routes stages to different models so one model's perspective does not dominate. Keys are `specialist`, `challenge`, `synthesis`, `focus_response`, `repair`, `report_explanation` and the roles `operating_quality`, `event_context`, `market_context`; a role overrides `specialist`, responses follow their specialist, and unset stages keep `quick_think_llm` (synthesis: `deep_think_llm`). Each entry takes `provider`, `model` and optional `effort` and positive `max_tokens`. `repair` takes precedence over the stage being repaired; `report_explanation` routes the independent Web explanation job. Supported DeepSeek and Bailian models also accept [`thinking`](evidence-research.md#model-behavior). A stage on another provider uses that provider's default endpoint. The CLI checks the credentials or ChatGPT account for every selected provider before dispatch.
Saved runs that used `run.deepseek_task_efforts` retain those settings on resume.

```json
"stage_models": {
  "specialist": {"provider": "deepseek", "model": "deepseek-flash"},
  "challenge": {"provider": "anthropic", "model": "claude-opus-4-8", "effort": "high"},
  "synthesis": {"provider": "openai", "model": "gpt-5.6"}
}
```

Use `"insight_experiment": "compact"` or `"columnar"` in the `run` object
only for the [opt-in V9 cost experiment](../contracts/research-record.md).
Omit it for the default policy. The Web API accepts the same optional field
on the run request; the standard Web form keeps the default.

### Decision verification

Decision verification is off by default. Set `run.jev_verification_enabled` to `true` in local JSON
(requires `OPENROUTER_API_KEY`) to enable it; it then uses Perplexity Decider Flash first, with a paid
Jev fallback. Set `run.jev_model` to `typesafe/jev-1.14` to reverse the order. See
[Decision verification and Challenge](evidence-research.md#decision-verification-and-challenge)
for the shared fallback and failure rules.

### Preflight and scripting

```bash
tradingagents analyze --ticker 002130 --plan
tradingagents analyze --ticker 002130 --json --output report.md --citation-style numbered > events.jsonl
tradingagents analyze --resume RUN_ID --json
```

- `--plan` previews a **new** request: resolved ticker, cutoff, model routing, language, search and decision verification switches, and configured execution timeout. It does not start a run, access an account, fetch data, or check provider credentials and quotas. Edit the flags or config before running the command without `--plan`. Combine it with `--json` for a single machine-readable plan record.
- `--json` is non-interactive: provide `--ticker`, a configured `run.ticker`, or `--resume`. The CLI does not display Markdown on stdout in this mode; use `--output` for an additional file. Diagnostics go to stderr. Stdout is JSON Lines with `schema_version: 1`: `command.started` marks an accepted run command, durable event lines carry `type`, `run_id`, `sequence`, `timestamp`, `actor_id`, and `status` without internal payloads, and `command.result` is the command's terminal record. Completed resume skips execution and may produce no new durable events. CLI argument parser errors can occur before the stream starts.
- Exit codes: **0** for a plan or verified publication with successful requested export, **1** for command failure (including export or stream output failure), **2** for invalid arguments or request configuration, and **130** for interruption. Check the terminal `command.result`, not just `run.completed`: an export can fail after research is published (`status: "failed"`, `reason: "report_output"`, `published: true`). A pipe already closed at the initial JSONL write stops the command without dispatch; losing the stream after dispatch does not rewrite the durable outcome. There is no separate exit code for a stage hitting its local budget.
- `--citation-style numbered` applies only to a requested `--output` or interactive `--show`. It numbers sources, not saved opinions, and keeps unresolved references visible. `--output` in numbered or JSON mode must be outside the run store. The canonical saved Markdown, Insight JSON and Web Reader are not renumbered.

### Saved runs and recovery

Every run saves attempts, evidence, stage results, canonical Insight report and Markdown under `~/.tradingagents/cli/runs/`. `--run-dir` selects another CLI store. CLI holds an exclusive writer lock separately from the Web store, so both adapters may operate concurrently without sharing a writer. `--output` makes an additional Markdown export; `--show` displays it in the terminal. Saved reports are always persisted as part of completion.

Ctrl+C records interruption. Resume reuses the saved request and spent budgets. Unknown dispatched outcomes stay spent; resume never upgrades a request or repeats an unknown attempt. Use the original local provider credentials; endpoint credentials are reattached at runtime only when the endpoint's semantic identity matches. Completed resume only verifies and reads the committed report. A partial report may preserve usable research while withholding its overall rating.

See [resume compatibility](../contracts/research-record.md#budgets-and-durable-execution) for changes
to the saved execution policy that require a new run.

Configuration failures exit before model/data dispatch. Execution failures remain failures with saved state; publication must pass its durable authorization barrier and produce the canonical report before completion is announced. No CLI invocation clears historical data or checkpoints.
