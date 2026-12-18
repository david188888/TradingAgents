# Wind integration scope

Status: Current

V9 company-research collection does not dispatch Wind during prefetch: Wind never joins the minimum
evidence package and no query is issued on its own. A specialist may still request the `wind_enrich`
capability card on an explicit gap; the gateway then uses the local Wind CLI (`wind_enabled` plus a
resolvable CLI) for that bounded request only, and the card is hidden when either is missing. Existing
source adapters do not imply admission to the maintained workflow. See
[A-share source capabilities](../operations/a-share-data-capabilities.md) and the
[current architecture](../../ARCHITECTURE.md). Retired classic graph and preset instructions no longer
apply.

## CLI contract (wind-mcp-skill 4.x)

`tradingagents/dataflows/wind_provider.py` supports only wind-mcp-skill 4.x (validated against
4.0.0); the CLI path resolves to unavailable when `scripts/mcp.mjs` declares another major. The
transport runs `node cli.mjs call <toolName> '<params JSON>'` with fixed tool names and never runs
`search`. Success prints Wind's result text as-is; failure exits 1 with one line
`{"ok":false,"code","message","status"}`, classified by `code` and HTTP-style `status`.

| Capability | 4.0.0 tool |
| --- | --- |
| Index snapshot / history / profile / fundamentals | `get_index_price_indicators`, `get_index_kline`, `get_index_basicinfo`, `get_index_fundamentals` (unchanged names and params) |
| EDB search / series | `economic_search_indicator` `{question}`, `economic_get_indicator_series` `{metricCodes, startDate, endDate}` |
| Equity risk metrics, forward-adjusted stock kline | No 4.0.0 equivalent: `get_risk_metrics` and `get_stock_kline` are retired, so both functions raise `WindNotConfiguredError` without calling Wind |

The installed skill auto-updates daily; `tests/test_wind_provider.py::TestInstalledSkillVersion`
flags version drift, and fixtures under `tests/fixtures/wind/` are captured 4.0.0 output.
