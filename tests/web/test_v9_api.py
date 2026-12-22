"""Current HTTP admission, durable publication, cancellation and historical rejection."""
import hashlib
import json
import threading
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from scripts.e2e_server import InsightFixtureCaller, InsightFixtureSources
from tradingagents.execution.native_runner import NativeRunner
from tradingagents.llm_clients.chatgpt_auth import ChatGPTAuth
from tradingagents.runtime.research_checkpoint import CHECKPOINT_BLOB_KIND, CHECKPOINT_KIND
from tradingagents.runtime.run_models import RunSnapshot
from tradingagents.runtime.store import RunStore
from tradingagents.web.api import create_app
from tradingagents.web.manager import SingleRunManager

BODY = {"ticker": "002130.SZ", "analysis_date": "2026-10-28", "llm_provider": "deepseek",
    "quick_think_llm": "deepseek-v4-flash", "deep_think_llm": "deepseek-v4-pro", "output_language": "Chinese"}


@contextmanager
def workbench(tmp_path, *, caller=None, environment=None):
    store = RunStore(tmp_path / "runs")
    calls = []

    def factory(request, observer):
        fixture = caller or InsightFixtureCaller()

        class Caller:
            def __call__(self, stage, context, *, phase="main"):
                calls.append(stage)
                return fixture(stage, context, phase=phase)

            def call_jev_verification(self, insight_id, insight_state, questions):
                return fixture.call_jev_verification(insight_id, insight_state, questions)

        return NativeRunner(observer, sources_factory=InsightFixtureSources,
            caller_factory=lambda **kwargs: Caller())

    manager = SingleRunManager(store, runner_factory=factory)
    manager.explanations.start = lambda run_id: None
    app = create_app(manager=manager, environment={"DEEPSEEK_API_KEY": "offline-key", **(environment or {})},
        chatgpt_auth=ChatGPTAuth(tmp_path / "auth"))
    with TestClient(app) as client:
        yield client, manager, store, calls


def test_current_http_flow_publishes_exact_insight_and_stage_views(tmp_path):
    with workbench(tmp_path) as (client, manager, store, calls):
        response = client.post("/api/runs", json={**BODY, "ticker": "002130"})
        assert response.status_code == 201, response.text
        run_id = response.json()["run_id"]
        completed = manager.wait(run_id, timeout=5)
        assert completed.status == "completed", completed.error_message
        assert calls == ["operating_quality", "challenge", "synthesis"]
        report = client.get(f"/api/runs/{run_id}/reader/record").json()
        assert report["state"] == "insight_ready"
        assert report["record"]["schema_version"] == "insight-research-v1"
        assert completed.ticker == report["record"]["ticker"] == "002130.SZ"
        assert report["record"]["synthesis"]["stance"] == "neutral"
        process = client.get(f"/api/runs/{run_id}/reader/process").json()
        assert process["availability"] == "ready"
        assert {role["role_key"]: role["status"] for role in process["roles"]}["code_checks"] == "completed"
        assert client.get(f"/api/runs/{run_id}/reader/agents/operating_quality").json()["insight_record"] == report["record"]
        assert client.get(f"/api/runs/{run_id}/audit").status_code == 200
        blob = next((store.root / run_id / CHECKPOINT_BLOB_KIND).glob("*.json"))
        assert client.get(f"/api/runs/{run_id}/artifacts/{CHECKPOINT_BLOB_KIND}:{blob.stem}").status_code == 404
        checkpoint = next(e.payload for e in store.read_events(run_id) if e.payload.get("kind") == CHECKPOINT_KIND)
        raw = client.get(f"/api/runs/{run_id}/artifacts/{checkpoint['artifact_id']}")
        assert raw.status_code == 200 and raw.json()["version"] == 2
        assert hashlib.sha256(raw.content).hexdigest() == checkpoint["content_sha256"]
        assert (store.root / run_id / "reports/complete_report.md").is_file()
        assert "offline-key" not in json.dumps(completed.as_dict())
        snapshot = client.get(f"/api/runs/{run_id}").json()
        assert not {"selected_analysts", "max_debate_rounds", "horizon", "holding_context"} & snapshot.keys()
        assert len(client.get("/api/runs").json()) == 1
        for endpoint in ("view", "reader", "reader/package", "catalyst"):
            assert client.get(f"/api/runs/{run_id}/{endpoint}").status_code == 404


def test_stage_models_are_admitted_frozen_and_require_every_provider_key(tmp_path):
    stages = {"challenge": {"provider": "deepseek", "model": "deepseek-v4-pro", "effort": "max"}}
    with workbench(tmp_path) as (client, manager, store, calls):
        response = client.post("/api/runs", json={**BODY, "stage_models": stages})
        assert response.status_code == 201, response.text
        snapshot = manager.wait(response.json()["run_id"], timeout=5)
        assert snapshot.metadata["effective_config"]["stage_models"] == stages
        missing = client.post("/api/runs", json={**BODY, "stage_models": {
            "synthesis": {"provider": "qwen-cn", "model": "qwen3.7-max"}}})
        assert missing.status_code == 422
        assert missing.json()["detail"]["fields"] == ["stage_models.synthesis.provider"]
        assert client.post("/api/runs", json={**BODY, "stage_models": {
            "risk": {"provider": "deepseek", "model": "x"}}}).status_code == 422
        assert client.post("/api/runs", json={**BODY, "stage_models": {
            "synthesis": {"provider": "chatgpt", "model": "gpt-5.6"}}}).status_code == 422
        assert len(store.list_runs()) == 1


@pytest.mark.parametrize("configured", [False, True])
def test_bailian_workbench_catalog_and_run_admission(tmp_path, configured):
    environment = {"BAILIAN_API_KEY": "offline-bailian-key"} if configured else {}
    with workbench(tmp_path, environment=environment) as (client, manager, store, _calls):
        config = client.get("/api/config").json()
        provider = next((p for p in config["providers"] if p["id"] == "bailian"), None)
        assert provider is not None
        assert provider["configured"] is configured
        assert "offline-bailian-key" not in json.dumps(config)
        labels = config["financial_field_labels"]
        assert labels["income.revenue"] == "营业收入"
        assert labels["cashflow.c_pay_acq_const_fiolta"] == "购建长期资产支付的现金"
        for tier in ("quick", "deep"):
            assert {m["id"] for m in provider["models"][tier]} == {"deepseek-v4.1-flash-1017", "kimi-k3.1-pro"}

        stages = {"challenge": {"provider": "bailian", "model": "kimi-k3.1-pro"}}
        response = client.post("/api/runs", json={**BODY, "llm_provider": "bailian",
            "quick_think_llm": "deepseek-v4.1-flash-1017", "deep_think_llm": "kimi-k3.1-pro",
            "stage_models": stages})
        if configured:
            assert response.status_code == 201, response.text
            snapshot = manager.wait(response.json()["run_id"], timeout=5)
            assert snapshot.status == "completed", snapshot.error_message
            assert snapshot.metadata["effective_config"]["stage_models"] == stages
            assert "offline-bailian-key" not in json.dumps(snapshot.as_dict())
        else:
            assert response.status_code == 422
            assert response.json()["detail"]["code"] == "missing_configuration"
            assert store.list_runs() == []


@pytest.mark.parametrize("configured", [False, True])
def test_jev_verification_admission_requires_openrouter_key(tmp_path, configured):
    environment = {"OPENROUTER_API_KEY": "offline-openrouter-key"} if configured else {}
    with workbench(tmp_path, environment=environment) as (client, manager, store, _calls):
        response = client.post("/api/runs", json={**BODY, "jev_verification_enabled": True,
            "jev_model": "typesafe/jev-1.14"})
        if configured:
            assert response.status_code == 201, response.text
            snapshot = manager.wait(response.json()["run_id"], timeout=5)
            assert snapshot.status == "completed", snapshot.error_message
            config = snapshot.metadata["effective_config"]
            assert config["jev_verification_enabled"] is True
            assert config["jev_model"] == "typesafe/jev-1.14"
            assert "offline-openrouter-key" not in json.dumps(snapshot.as_dict())
        else:
            assert response.status_code == 422
            assert response.json()["detail"]["code"] == "missing_configuration"
            assert store.list_runs() == []


@pytest.mark.parametrize("field,value", [("research_profile", "classic"), ("research_profile", "catalyst_v1"),
    ("ticker", "AAPL"), ("mode", "holding_review"), ("selected_analysts", ["market"]), ("research_depth", 2)])
def test_retired_or_non_a_share_requests_reject_before_worker(tmp_path, field, value):
    with workbench(tmp_path) as (client, _manager, store, calls):
        assert client.post("/api/runs", json={**BODY, field: value}).status_code == 422
        assert calls == [] and store.list_runs() == []


def test_retired_runs_are_skipped_and_return_explicit_unsupported_response(tmp_path):
    with workbench(tmp_path) as (client, _manager, store, calls):
        snapshot = RunSnapshot.create(ticker="002130.SZ", analysis_date="2026-10-28")
        store.create_run(snapshot)
        path = store.root / snapshot.run_id / "run.json"
        payload = json.loads(path.read_text())
        payload["metadata"]["native_workflow_version"] = "evidence-production-v8"
        path.write_text(json.dumps(payload))
        assert client.get("/api/runs").json() == []
        for suffix, method in [("", client.get), ("/resume", client.post), ("/retry", client.post), ("/reader/record", client.get)]:
            response = method(f"/api/runs/{snapshot.run_id}{suffix}")
            assert response.status_code == 409
            assert response.json()["detail"]["code"] == "unsupported_research_version"
        assert json.loads(path.read_text()) == payload and calls == []


def test_cancellation_during_specialist_work_prevents_publication(tmp_path):
    started, release = threading.Event(), threading.Event()

    def caller(stage, context, *, phase="main"):
        started.set()
        assert release.wait(5)
        return InsightFixtureCaller()(stage, context, phase=phase)

    with workbench(tmp_path, caller=caller) as (client, manager, store, _calls):
        response = client.post("/api/runs", json=BODY)
        run_id = response.json()["run_id"]
        assert started.wait(5)
        try:
            assert client.post(f"/api/runs/{run_id}/cancel").status_code == 202
        finally:
            release.set()
        assert manager.wait(run_id, timeout=5).status == "cancelled"
        assert not (store.root / run_id / "reports").exists()
        assert not any(e.payload.get("public_contract") == "insight-research-v1" for e in store.read_events(run_id))


@pytest.mark.parametrize("ticker", ["AAPL", "0700.HK"])
def test_batch_validation_and_creation_reject_non_a_share_before_worker(tmp_path, monkeypatch, ticker):
    monkeypatch.setattr("tradingagents.web.api.resolve_input_candidates", lambda value: [("Foreign company", ticker)])
    with workbench(tmp_path) as (client, _manager, store, calls):
        assert client.post("/api/batches/validate", json={"inputs": [ticker]}).status_code == 422
        config = {key: value for key, value in BODY.items() if key != "ticker"}
        assert client.post("/api/batches", json={"entries": [{"input": ticker, "config": config}]}).status_code == 422
        assert calls == [] and store.list_runs() == []


def test_current_v9_snapshot_discards_retired_unused_fields_without_rewrite(tmp_path):
    with workbench(tmp_path) as (client, _manager, store, _calls):
        snapshot = RunSnapshot.create(ticker="002130.SZ", analysis_date="2026-10-28")
        store.create_run(snapshot)
        path = store.root / snapshot.run_id / "run.json"
        payload = json.loads(path.read_text())
        payload.update(selected_analysts=["market"], max_debate_rounds=1, max_risk_discuss_rounds=1,
            horizon="medium", holding_context=None, resume_fingerprint=None, runtime_semantics_hash=None,
            agent_state_schema_sha256=None)
        path.write_text(json.dumps(payload))
        assert client.get(f"/api/runs/{snapshot.run_id}").status_code == 200
        assert len(client.get("/api/runs").json()) == 1
        assert client.post(f"/api/runs/{snapshot.run_id}/resume").status_code == 409
        assert json.loads(path.read_text()) == payload


def test_old_batch_history_and_scheduler_do_not_admit_retired_children(tmp_path):
    from tradingagents.runtime.batch_models import BatchItem, BatchSnapshot
    with workbench(tmp_path) as (client, manager, store, calls):
        snapshot = RunSnapshot.create(ticker="002130.SZ", analysis_date="2026-10-28")
        store.create_run(snapshot)
        batch = BatchSnapshot.create(items=(BatchItem(input_value="002130.SZ", company_name="Synthetic company",
            ticker=snapshot.ticker, market="A-share", run_id=snapshot.run_id, ordinal=0),))
        store.create_batch(batch)
        path = store.root / snapshot.run_id / "run.json"
        payload = json.loads(path.read_text())
        payload["metadata"]["native_workflow_version"] = "evidence-production-v8"
        payload["metadata"]["batch_id"] = batch.batch_id
        path.write_text(json.dumps(payload))
        manifest = store.root / "batches" / (batch.batch_id + ".json")
        before = manifest.read_bytes()
        assert client.get("/api/batches").json() == []
        assert manager.recover_startup() == ()
        manager.scheduler.queue_run(snapshot.run_id)
        manager.scheduler.drain()
        assert calls == [] and manager.active_run_ids == ()
        assert manifest.read_bytes() == before and json.loads(path.read_text()) == payload


def test_default_decision_failure_is_terminal_and_publishes_no_report(tmp_path):
    from tradingagents.execution.insight_model import InsightUnavailable

    class DecisionFailure(InsightFixtureCaller):
        def call_jev_verification(self, insight_id, insight_state, questions):
            raise InsightUnavailable("both decision models unavailable")

    with workbench(tmp_path, caller=DecisionFailure(),
                   environment={"OPENROUTER_API_KEY": "offline-openrouter"}) as (client, manager, store, calls):
        defaults = client.get("/api/config").json()["defaults"]
        assert defaults["jev_verification_enabled"] is False
        assert defaults["jev_model"] == "perplexity/pplx-decider-flash-v1.3:free"

        response = client.post("/api/runs", json={**BODY, "jev_verification_enabled": True})
        assert response.status_code == 201, response.text
        run_id = response.json()["run_id"]
        snapshot = manager.wait(run_id, timeout=5)
        assert snapshot.status == "failed", snapshot.error_message
        assert snapshot.error_category == "decision_verification"
        assert "both decision models unavailable" in snapshot.error_message
        roles = client.get(f"/api/runs/{run_id}/reader/process").json()["roles"]
        verification = next(role for role in roles if role["role_key"] == "jev_verify")
        assert verification["status"] == "failed"
        assert verification["output_availability"] == "not_recorded"
        agents = f"/api/runs/{run_id}/reader/agents"
        verification_output = client.get(f"{agents}/jev_verify").json()
        assert verification_output["availability"] == "not_recorded"
        assert verification_output.get("insight_record") is None
        specialist = client.get(f"{agents}/operating_quality").json()
        assert specialist["availability"] == "insight_stage_available"
        assert specialist["insight_record"]["insights"]
        assert calls == ["operating_quality"]
        assert not (store.root / run_id / "reports/complete_report.md").exists()
