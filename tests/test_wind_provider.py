"""Tests for the Wind AIFin Market data provider.

Covers:
- Symbol conversion and index registry
- Response parsing (tables, EDB series, numeric coercion, INVALID→null)
- Error classification (CLI envelopes → typed exceptions)
- Transport safety (realpath, 4.x gate, inline JSON params, no key in argv)
- Config feature flag and typed unavailability
- Installed skill version drift detection
- Live smoke (skipped without WIND_API_KEY)
"""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tradingagents.dataflows import wind_provider as wind_provider_module
from tradingagents.dataflows.config import config_scope, get_config
from tradingagents.dataflows.errors import VendorNotConfiguredError
from tradingagents.dataflows.wind_provider import (
    SKILL_VERSION,
    WindAuthError,
    WindCliTransport,
    WindEnvelope,
    WindError,
    WindNetworkError,
    WindNotConfiguredError,
    WindParamError,
    WindRateLimitError,
    WindTransport,
    _coerce_numeric,
    _extract_edb_series,
    _extract_tables,
    _parse_envelope,
    get_equity_risk_metrics,
    get_index_fundamentals,
    get_index_history,
    get_index_profile,
    get_index_snapshot,
    get_macro_series,
    get_stock_adjusted_price_history,
    resolve_index_code,
    search_macro_series,
    set_transport,
    to_wind_symbol,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "wind"


@pytest.fixture
def wind_enabled():
    """Enable Wind in config for the duration of a test."""
    with config_scope({"wind_enabled": True}):
        yield


@pytest.fixture
def mock_transport():
    """Replace the singleton transport with a MagicMock."""
    mock = MagicMock(spec=WindTransport)
    set_transport(mock)
    yield mock
    set_transport(None)


def _envelope_from_fixture(name: str, tool: str) -> WindEnvelope:
    """Parse a captured wind-mcp-skill 4.0.0 stdout fixture into a WindEnvelope."""
    stdout = (FIXTURES_DIR / name).read_text(encoding="utf-8")
    return _parse_envelope(stdout, tool)


# ---------------------------------------------------------------------------
# 1. Symbol conversion
# ---------------------------------------------------------------------------


class TestSymbolConversion:
    def test_ss_to_sh(self):
        assert to_wind_symbol("600519.SS") == "600519.SH"
        assert to_wind_symbol("000001.SS") == "000001.SH"

    def test_sz_unchanged(self):
        assert to_wind_symbol("000001.SZ") == "000001.SZ"
        assert to_wind_symbol("300750.SZ") == "300750.SZ"

    def test_bj_unchanged(self):
        assert to_wind_symbol("920982.BJ") == "920982.BJ"

    def test_already_wind_code_passthrough(self):
        assert to_wind_symbol("000300.SH") == "000300.SH"
        assert to_wind_symbol("600519.SH") == "600519.SH"
        assert to_wind_symbol("AAPL.O") == "AAPL.O"

    def test_bare_code_rejected(self):
        with pytest.raises(ValueError, match="Cannot convert bare code"):
            to_wind_symbol("600519")
        with pytest.raises(ValueError, match="Cannot convert bare code"):
            to_wind_symbol("000001")

    def test_unrecognised_format(self):
        with pytest.raises(ValueError, match="Unrecognised symbol"):
            to_wind_symbol("not-a-symbol")

    def test_case_insensitive(self):
        assert to_wind_symbol("600519.ss") == "600519.SH"


class TestIndexRegistry:
    def test_resolve_by_wind_code(self):
        assert resolve_index_code("000300.SH") == "000300.SH"

    def test_resolve_by_internal_canonical(self):
        assert resolve_index_code("000300.SS") == "000300.SH"

    def test_resolve_by_chinese_name(self):
        assert resolve_index_code("沪深300") == "000300.SH"
        assert resolve_index_code("创业板指") == "399006.SZ"

    def test_resolve_unknown_passes_through(self):
        # Unknown names are passed through for Wind NER to try
        assert resolve_index_code("中证军工指数") == "中证军工指数"

    def test_index_registry_has_major_indices(self):
        from tradingagents.dataflows.wind_provider import _INDEX_REGISTRY

        assert "000300.SH" in _INDEX_REGISTRY
        assert "000001.SH" in _INDEX_REGISTRY
        assert "399001.SZ" in _INDEX_REGISTRY
        assert _INDEX_REGISTRY["000300.SH"]["name"] == "沪深300"


class TestAdjustedStockHistory:
    def test_unavailable_in_skill_4_without_calling_wind(self, wind_enabled, mock_transport):
        with pytest.raises(WindNotConfiguredError, match="no verified forward-adjusted"):
            get_stock_adjusted_price_history("603019.SS", "2026-08-11", "2026-08-12")
        mock_transport.call.assert_not_called()


# ---------------------------------------------------------------------------
# 2. Response parsing
# ---------------------------------------------------------------------------


class TestNumericCoercion:
    def test_string_number(self):
        assert _coerce_numeric("4690.92") == 4690.92
        assert _coerce_numeric("18493914800") == 18493914800

    def test_native_number(self):
        assert _coerce_numeric(0.8767) == 0.8767
        assert _coerce_numeric(300) == 300

    def test_invalid_sentinels_to_none(self):
        for v in ("INVALID", "N/A", "--", "-", "", "null", "None"):
            assert _coerce_numeric(v) is None

    def test_none_to_none(self):
        assert _coerce_numeric(None) is None

    def test_thousand_separators(self):
        assert _coerce_numeric("1,234,567.89") == 1234567.89

    def test_percent_stripped(self):
        assert _coerce_numeric("24.5%") == 24.5

    def test_unparseable_returns_none(self):
        assert _coerce_numeric("abc") is None

    def test_non_finite_returns_none(self):
        for value in ("inf", "-inf", "Infinity", "-Infinity", float("inf")):
            assert _coerce_numeric(value) is None

    def test_bool_is_numeric_integer(self):
        assert _coerce_numeric(True) == 1
        assert _coerce_numeric(False) == 0


class TestTableExtraction:
    def test_extract_from_price_indicators(self):
        envelope = _envelope_from_fixture(
            "index_snapshot.raw.json", "get_index_price_indicators"
        )
        tables = _extract_tables(envelope.data)
        assert len(tables) == 1
        t = tables[0]
        assert "最新成交价" in t.columns
        assert "Wind代码" in t.columns
        assert len(t.rows) == 1
        # Numeric string should be coerced
        row = t.row_dicts()[0]
        assert row["最新成交价"] == 3990.7
        assert row["Wind代码"] == "000300.SH"

    def test_extract_from_kline(self):
        envelope = _envelope_from_fixture("index_kline.raw.json", "get_index_kline")
        tables = _extract_tables(envelope.data)
        assert len(tables) == 1
        t = tables[0]
        assert "TIME" in t.columns
        assert "OPEN" in t.columns
        assert len(t.rows) == 4
        # All OHLC values should be numeric
        for row in t.rows:
            assert isinstance(row[1], (int, float))  # OPEN

    def test_extract_from_fundamentals(self):
        envelope = _envelope_from_fixture(
            "index_fundamentals.raw.json", "get_index_fundamentals"
        )
        tables = _extract_tables(envelope.data)
        assert len(tables) == 1
        t = tables[0]
        assert "最新PE" in t.columns
        row = t.row_dicts()[0]
        assert row["最新PE"] == 13.1809
        assert row["最新PB"] == 1.3683

    def test_empty_tables(self):
        assert _extract_tables(None) == []
        assert _extract_tables({}) == []
        # columns is an empty list — not a valid table
        assert _extract_tables({"data": {"rows": [], "columns": []}}) == []
        # columns is list of strings (not dicts) — not a valid table
        assert _extract_tables({"data": {"rows": [], "columns": ["a"]}}) == []

    def test_malformed_rows_are_ignored(self):
        data = {
            "data": {
                "columns": [{"name": "value", "type": "number"}],
                "rows": "not a list",
            }
        }
        assert _extract_tables(data) == []


class TestEdbExtraction:
    def test_search_results(self):
        envelope = _envelope_from_fixture(
            "edb_search_gdp.raw.json", "economic_search_indicator"
        )
        series = _extract_edb_series(envelope.data)
        assert len(series) == 4
        assert series[0].code == "M5567876"
        assert series[0].name == "中国:GDP:现价:当季值"
        assert series[0].freq == "季"
        assert series[0].unit == "亿元"

    def test_fetch_results(self):
        envelope = _envelope_from_fixture(
            "edb_series_gdp.raw.json", "economic_get_indicator_series"
        )
        series = _extract_edb_series(envelope.data)
        assert len(series) == 1
        s = series[0]
        assert s.code == "M0001395"
        assert s.unit == "亿元"
        assert s.dates == ("20251231",)
        assert s.values == (1401879.174628,)

    def test_malformed_items_are_skipped(self):
        data = {
            "data": {
                "data": ["bad", None, {"meta": {"code": "X"}, "date": [], "value": []}]
            }
        }
        series = _extract_edb_series(data)
        assert len(series) == 1
        assert series[0].code == "X"


# ---------------------------------------------------------------------------
# 3. Error classification
# ---------------------------------------------------------------------------


class TestErrorClassification:
    """wind-mcp-skill 4.x prints one flat ``{"ok": false, ...}`` line on failure."""

    @staticmethod
    def _flat(code: str, status: int | None = None, message: str = "test error") -> str:
        payload: dict = {"ok": False, "code": code, "message": message}
        if status is not None:
            payload["status"] = status
        return json.dumps(payload, ensure_ascii=False)

    @pytest.mark.parametrize(
        "code,status,exception",
        [
            ("AUTH_ERROR", 401, WindAuthError),
            ("PERMISSION_DENIED", 403, WindAuthError),
            ("TOOL_ERROR", 429, WindRateLimitError),
            ("SERVICE_ERROR", 429, WindRateLimitError),
            ("SERVICE_ERROR", 503, WindNetworkError),
            ("TOOL_ERROR", 500, WindNetworkError),
            ("NETWORK_ERROR", None, WindNetworkError),
            ("TIMEOUT", None, WindNetworkError),
            ("TOOL_ERROR", 400, WindParamError),
            ("USAGE_ERROR", None, WindParamError),
            ("LEGACY_USAGE", None, WindParamError),
            ("NODE_TOO_OLD", None, WindNotConfiguredError),
        ],
    )
    def test_flat_error_classes(self, code, status, exception):
        with pytest.raises(exception) as info:
            _parse_envelope(self._flat(code, status), "get_index_kline")
        assert code in str(info.value)

    def test_unknown_tool_is_param_error(self):
        # Captured live from wind-mcp-skill 4.0.0 for a retired 2.x tool name.
        raw = self._flat(
            "TOOL_ERROR", 400,
            "未知工具 get_risk_metrics，请先调用 market_search_tools，从返回的工具中选择。",
        )
        with pytest.raises(WindParamError, match="未知工具"):
            _parse_envelope(raw, "get_risk_metrics")

    def test_unknown_error_code(self):
        with pytest.raises(WindError):
            _parse_envelope(self._flat("SOMETHING_NEW"), "x")

    def test_plain_text_result_is_data_not_error(self):
        envelope = _parse_envelope("没找到数据\n", "get_index_kline")
        assert envelope.data == "没找到数据"
        assert _extract_tables(envelope.data) == []


class TestCliErrorClassification:
    """Test that non-zero CLI exits are classified correctly."""

    def test_classify_from_stdout_json(self):
        from tradingagents.dataflows.wind_provider import _classify_cli_error

        stdout = json.dumps({"ok": False, "code": "AUTH_ERROR", "message": "bad key", "status": 401})
        exc = _classify_cli_error(stdout, "", "get_index_kline")
        assert isinstance(exc, WindAuthError)

    def test_classify_empty_output(self):
        from tradingagents.dataflows.wind_provider import _classify_cli_error

        exc = _classify_cli_error("", "", "get_index_kline")
        assert isinstance(exc, WindNetworkError)


# ---------------------------------------------------------------------------
# 4. Transport safety
# ---------------------------------------------------------------------------


class TestWindCliTransport:
    """Test that the transport uses safe subprocess invocation."""

    def test_init_without_key_raises(self, monkeypatch):
        monkeypatch.delenv("WIND_API_KEY", raising=False)
        with pytest.raises(WindNotConfiguredError, match="WIND_API_KEY"):
            WindCliTransport(api_key="")

    def test_resolve_cli_path_symlink(self, monkeypatch, tmp_path):
        """The CLI path must be resolved to realpath (IS_MAIN bug workaround)."""
        # Create a fake cli.mjs
        real_cli = tmp_path / "real_cli.mjs"
        real_cli.write_text("// fake")
        (tmp_path / "mcp.mjs").write_text("export const SKILL_VERSION = '4.0.0';")
        link_dir = tmp_path / "link_dir"
        link_dir.mkdir()
        link_cli = link_dir / "cli.mjs"
        link_cli.symlink_to(real_cli)

        monkeypatch.setenv("WIND_CLI_PATH", str(link_cli))
        from tradingagents.dataflows.wind_provider import _resolve_cli_path

        resolved = _resolve_cli_path()
        assert os.path.islink(link_cli)  # still a symlink
        assert resolved == str(real_cli)  # but resolved to real path

    @pytest.mark.parametrize("mcp_text", [None, "export const SKILL_VERSION = '2.0.4';"])
    def test_resolve_cli_path_rejects_non_4x_skill(self, monkeypatch, tmp_path, mcp_text):
        cli = tmp_path / "cli.mjs"
        cli.write_text("// fake")
        if mcp_text is not None:
            (tmp_path / "mcp.mjs").write_text(mcp_text)
        monkeypatch.setenv("WIND_CLI_PATH", str(cli))
        from tradingagents.dataflows.wind_provider import _resolve_cli_path

        with pytest.raises(WindNotConfiguredError, match="not version 4.x"):
            _resolve_cli_path()

    def test_call_passes_inline_json_and_no_key_in_argv(self, monkeypatch, tmp_path):
        """Verify the 4.x argv shape (call <tool> <json>) and no key in argv."""
        fake_cli = tmp_path / "cli.mjs"
        fake_cli.write_text("// fake")

        captured_args = None
        captured_env = None

        def fake_run(argv, **kwargs):
            nonlocal captured_args, captured_env
            captured_args = argv
            captured_env = kwargs.get("env", {})
            # 4.x prints Wind's tool result text as-is
            result = MagicMock()
            result.returncode = 0
            result.stdout = json.dumps({"data": {}, "error": None})
            result.stderr = ""
            return result

        monkeypatch.setattr(subprocess, "run", fake_run)

        transport = WindCliTransport(
            cli_path=str(fake_cli),
            api_key="ak_testsecret123",
        )
        envelope = transport.call(
            "get_index_basicinfo", {"question": "查询000300.SH指数的基本信息"}
        )
        assert envelope.data == {"data": {}, "error": None}

        # Verify argv structure: node cli.mjs call <toolName> <params JSON>
        assert captured_args is not None
        assert len(captured_args) == 5
        assert captured_args[:4] == ["node", str(fake_cli), "call", "get_index_basicinfo"]
        assert json.loads(captured_args[4]) == {"question": "查询000300.SH指数的基本信息"}
        # Key must NOT appear in argv
        argv_str = " ".join(captured_args)
        assert "testsecret" not in argv_str
        assert "WIND_API_KEY" not in argv_str
        # Key must be in env
        assert captured_env.get("WIND_API_KEY") == "ak_testsecret123"
        # shell=False
        # (verified by fake_run receiving kwargs, but let's check it's passed)

    def test_call_timeout_raises_network_error(self, monkeypatch, tmp_path):
        fake_cli = tmp_path / "cli.mjs"
        fake_cli.write_text("// fake")

        def fake_run(*args, **kwargs):
            raise subprocess.TimeoutExpired(cmd="node", timeout=60)

        monkeypatch.setattr(subprocess, "run", fake_run)
        transport = WindCliTransport(cli_path=str(fake_cli), api_key="test")
        with pytest.raises(WindNetworkError, match="timed out"):
            transport.call("get_index_price_indicators", {"windcode": "000300.SH"})

    def test_no_output_raises_network_error(self, monkeypatch, tmp_path):
        fake_cli = tmp_path / "cli.mjs"
        fake_cli.write_text("// fake")

        result = MagicMock(returncode=0, stdout="", stderr="")
        monkeypatch.setattr(subprocess, "run", lambda *a, **kw: result)

        transport = WindCliTransport(cli_path=str(fake_cli), api_key="test")
        with pytest.raises(WindNetworkError, match="no output"):
            transport.call("get_index_price_indicators", {"windcode": "000300.SH"})

    def test_config_applied_to_transport(self, monkeypatch):
        """Configured timeout/concurrency must reach the lazy transport."""
        created: list[dict[str, object]] = []

        class FakeCliTransport:
            def __init__(self, **kwargs):
                created.append(kwargs)

        set_transport(None)
        monkeypatch.setattr(wind_provider_module, "WindCliTransport", FakeCliTransport)
        with config_scope(
            {"wind_enabled": True, "wind_max_concurrency": 1, "wind_request_timeout_seconds": 37}
        ):
            wind_provider_module.get_transport()
        set_transport(None)
        assert created == [{"max_concurrency": 1, "timeout": 37}]

    def test_subprocess_decodes_with_replacement(self, monkeypatch, tmp_path):
        fake_cli = tmp_path / "cli.mjs"
        fake_cli.write_text("// fake")
        captured_kwargs: dict[str, object] = {}

        def fake_run(*args, **kwargs):
            captured_kwargs.update(kwargs)
            return MagicMock(returncode=0, stdout="{}", stderr="")

        monkeypatch.setattr(subprocess, "run", fake_run)
        transport = WindCliTransport(cli_path=str(fake_cli), api_key="test")
        transport.call("get_index_price_indicators", {"windcode": "000300.SH"})
        assert captured_kwargs["encoding"] == "utf-8"
        assert captured_kwargs["errors"] == "replace"

    def test_concurrency_serialised(self, monkeypatch, tmp_path):
        """All calls should be serialised through the semaphore."""
        fake_cli = tmp_path / "cli.mjs"
        fake_cli.write_text("// fake")

        import threading
        import time

        active = 0
        max_active = 0
        lock = threading.Lock()

        def fake_run(*args, **kwargs):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.05)
            with lock:
                active -= 1
            result = MagicMock(returncode=0, stdout="{}", stderr="")
            return result

        monkeypatch.setattr(subprocess, "run", fake_run)
        transport = WindCliTransport(
            cli_path=str(fake_cli), api_key="test", max_concurrency=1
        )

        threads = [
            threading.Thread(
                target=transport.call,
                args=("get_index_price_indicators", {"windcode": f"{i:06d}.SH"}),
            )
            for i in range(4)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert max_active == 1, f"Expected max concurrency 1, got {max_active}"


# ---------------------------------------------------------------------------
# 7. Config / feature flag
# ---------------------------------------------------------------------------


class TestConfigFlag:
    def test_wind_enabled_by_default(self):
        assert get_config().get("wind_enabled") is True

    def test_explicitly_disabled_returns_data_unavailable(self):
        """Turning Wind off must still degrade gracefully without a crash."""
        with (
            config_scope({"wind_enabled": False}),
            pytest.raises(VendorNotConfiguredError, match="disabled"),
        ):
            get_equity_risk_metrics("600519.SH", window="1年")

    def test_enable_via_config_scope(self, wind_enabled):
        assert get_config().get("wind_enabled") is True

    def test_env_override(self, monkeypatch):
        import importlib

        monkeypatch.setenv("TRADINGAGENTS_WIND_ENABLED", "true")
        monkeypatch.setenv("TRADINGAGENTS_WIND_REQUEST_TIMEOUT_SECONDS", "45")
        monkeypatch.setenv("TRADINGAGENTS_WIND_STRICT_EDB_ALLOWLIST", "true")
        # Re-import to pick up env (the config is applied at module load)
        import tradingagents.default_config as dc

        importlib.reload(dc)
        assert dc.DEFAULT_CONFIG["wind_enabled"] is True
        assert dc.DEFAULT_CONFIG["wind_request_timeout_seconds"] == 45
        assert dc.DEFAULT_CONFIG["wind_strict_edb_allowlist"] is True
        # Reload again to reset
        monkeypatch.delenv("TRADINGAGENTS_WIND_ENABLED")
        monkeypatch.delenv("TRADINGAGENTS_WIND_REQUEST_TIMEOUT_SECONDS")
        monkeypatch.delenv("TRADINGAGENTS_WIND_STRICT_EDB_ALLOWLIST")
        importlib.reload(dc)
        assert dc.DEFAULT_CONFIG["wind_enabled"] is True


# ---------------------------------------------------------------------------
# 8. Contract hash drift detection
# ---------------------------------------------------------------------------


class TestInstalledSkillVersion:
    """Detect drift of the locally installed wind-mcp-skill (it auto-updates).

    If this fails, the skill changed version: re-validate the provider's tool
    names and output shapes against it before bumping SKILL_VERSION.
    """

    MCP_MJS = Path.home() / ".claude" / "skills" / "wind-mcp-skill" / "scripts" / "mcp.mjs"

    @pytest.mark.skipif(not MCP_MJS.exists(), reason="wind-mcp-skill not installed")
    @pytest.mark.unit
    def test_skill_version_constant(self):
        content = self.MCP_MJS.read_text(encoding="utf-8")
        assert f"SKILL_VERSION = '{SKILL_VERSION}'" in content, (
            f"installed wind-mcp-skill version does not match provider constant "
            f"'{SKILL_VERSION}'. Re-validate and update the pinned version."
        )


# ---------------------------------------------------------------------------
# 9. Provider functions with mock transport
# ---------------------------------------------------------------------------

def test_wind_card_hidden_without_a_risk_metrics_tool():
    with config_scope({"wind_enabled": True}):
        assert wind_provider_module.wind_requirement_available() is False


class TestProviderWithMock:
    """Test provider functions end-to-end with a mock transport and fixtures."""

    @pytest.fixture(autouse=True)
    def _setup(self, wind_enabled, mock_transport):
        self.mock = mock_transport

    def _mock_with_fixture(self, fixture_name, tool):
        self.mock.call.return_value = _envelope_from_fixture(fixture_name, tool)

    def test_index_snapshot(self):
        self._mock_with_fixture("index_snapshot.raw.json", "get_index_price_indicators")
        result = get_index_snapshot("000300.SH")
        assert "3990.7" in result
        assert "# Source: wind (get_index_price_indicators, skill 4.0.0)" in result
        assert "沪深300" not in result  # code is used, not name in header
        assert "000300.SH" in result
        assert hasattr(result, "coverage")
        assert result.coverage.item_count == 1
        self.mock.call.assert_called_once_with(
            "get_index_price_indicators", {"windcode": "000300.SH"}
        )

    def test_index_history(self):
        self._mock_with_fixture("index_kline.raw.json", "get_index_kline")
        result = get_index_history("000300.SH", "2026-12-08", "2026-12-12")
        assert "TIME" in result
        assert "OPEN" in result
        assert "4013.84" in result
        assert result.coverage.actual_start == "2026-12-08"
        assert result.coverage.actual_end == "2026-12-11"
        self.mock.call.assert_called_once_with(
            "get_index_kline",
            {"windcode": "000300.SH", "begin_date": "2026-12-08", "end_date": "2026-12-12", "period": "1d"},
        )

    def test_index_profile(self):
        self._mock_with_fixture("index_basicinfo.raw.json", "get_index_basicinfo")
        result = get_index_profile("000300.SH")
        assert "中证指数有限公司" in result
        assert "300" in result

    def test_index_fundamentals(self):
        self._mock_with_fixture("index_fundamentals.raw.json", "get_index_fundamentals")
        result = get_index_fundamentals("000300.SH")
        assert "13.1809" in result
        assert "1.3683" in result

    def test_edb_search(self):
        self._mock_with_fixture("edb_search_gdp.raw.json", "economic_search_indicator")
        result = search_macro_series("中国GDP")
        assert "M5567876" in result
        assert "M0001395" in result
        assert "国家统计局" in result
        assert "# Source: wind (economic_search_indicator, skill 4.0.0)" in result
        self.mock.call.assert_called_once_with("economic_search_indicator", {"question": "中国GDP"})

    def test_edb_fetch(self):
        self._mock_with_fixture("edb_series_gdp.raw.json", "economic_get_indicator_series")
        result = get_macro_series("M0001395", "2025-01-01", "2025-12-31")
        assert "1401879.174628" in result
        assert "20251231" in result
        assert result.coverage.item_count == 1
        assert result.coverage.source_id == "wind.economic_get_indicator_series"
        self.mock.call.assert_called_once_with(
            "economic_get_indicator_series",
            {"metricCodes": ["M0001395"], "startDate": "2025-01-01", "endDate": "2025-12-31"},
        )

    def test_risk_metrics_unavailable_without_calling_wind(self):
        with pytest.raises(WindNotConfiguredError, match="no risk-metrics tool"):
            get_equity_risk_metrics("600519.SS", window="1年")
        self.mock.call.assert_not_called()

    def test_index_snapshot_as_of_is_explicitly_latest_only(self):
        self._mock_with_fixture("index_snapshot.raw.json", "get_index_price_indicators")
        result = get_index_snapshot("000300.SH", as_of="2024-01-02")
        assert "Requested as-of: 2024-01-02; Wind endpoint returned latest" in result
        assert result.coverage.as_of != "2024-01-02"
        assert result.coverage.degradations

    def test_edb_csv_escapes_commas_and_quotes(self):
        envelope = WindEnvelope(
            tool_name="economic_get_indicator_series",
            data={
                "metrics": [{
                    "meta": {"code": "M0001395", "name": 'GDP, "seasonally adjusted"'},
                    "date": ["20241231"],
                    "value": [1.0],
                }]
            },
        )
        self.mock.call.return_value = envelope
        result = get_macro_series("M0001395", "2024-01-01", "2024-12-31")
        rows = list(csv.reader(io.StringIO(str(result).split("\n\n", 1)[1])))
        assert rows[1][1] == 'GDP, "seasonally adjusted"'
        assert len(rows[1]) == 7

    def test_strict_edb_allowlist_rejects_before_transport_call(self):
        with (
            config_scope({"wind_enabled": True, "wind_strict_edb_allowlist": True}),
            pytest.raises(WindParamError, match="not in Wind allowlist"),
        ):
            get_macro_series("M9999999", "2024-01-01", "2024-12-31")
        self.mock.call.assert_not_called()

    def test_no_data_raises(self):
        """Empty tables should raise NoMarketDataError."""
        empty_envelope = WindEnvelope(
            tool_name="get_index_price_indicators",
            data={"data": {"columns": ["a"], "rows": [], "unit": {}}, "error": None},
        )
        self.mock.call.return_value = empty_envelope
        from tradingagents.dataflows.errors import NoMarketDataError

        with pytest.raises(NoMarketDataError):
            get_index_snapshot("000300.SH")


# ---------------------------------------------------------------------------
# 10. Live smoke (requires WIND_API_KEY + wind_enabled)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.skipif(
    not os.environ.get("WIND_API_KEY"),
    reason="WIND_API_KEY not set; live smoke skipped",
)
class TestLiveSmoke:
    @pytest.fixture(autouse=True)
    def _setup(self):
        with config_scope({"wind_enabled": True}):
            # Reset transport singleton to pick up real key
            set_transport(None)
            yield
            set_transport(None)

    def test_live_index_snapshot(self):
        result = get_index_snapshot("000300.SH")
        assert "000300.SH" in result
        assert result.coverage.item_count >= 1

    def test_live_index_history(self):
        result = get_index_history("000300.SH", "2026-08-01", "2026-08-12")
        assert result.coverage.item_count >= 1

    def test_live_edb_search(self):
        result = search_macro_series("中国CPI")
        assert "M" in result  # EDB codes start with M
