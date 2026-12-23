"""V9 saved reports support both current explanation delivery policies offline."""

import json
import time
from types import SimpleNamespace

import pytest

from scripts.e2e_server import InsightFixtureCaller
from tests.web.test_v9_api import BODY, workbench
from tradingagents.agents.schemas._report_explanation import TARGET_POLICY
from tradingagents.agents.schemas._verification_plan import canonical_sha256
from tradingagents.execution.report_explanation import ExplanationService
from tradingagents.research.report_explanation import explanation_targets
from tradingagents.runtime.report_explanation import read_explanation_job, save_explanation_job
from tradingagents.web.report_explanation import load_explanation_record, project_report_explanation


@pytest.mark.parametrize("batched", [False, True])
@pytest.mark.parametrize("partial", [False, True])
def test_v9_explanations_preserve_rating_state_and_saved_focus(tmp_path, batched, partial):
    with workbench(tmp_path, caller=InsightFixtureCaller(fail_synthesis=partial)) as (client, manager, store, _calls):
        run_id = client.post("/api/runs", json={**BODY, "research_question": "核查客户风险"}).json()["run_id"]
        assert manager.wait(run_id, timeout=5).status == "completed"
        if batched:
            snapshot = store.read_snapshot(run_id)
            store.write_snapshot_atomic(snapshot.evolve(metadata={**snapshot.metadata, "research_delivery_policy": "evidence-packets-v1"}))
        before = client.get(f"/api/runs/{run_id}/reader/record").json()["record"]
        prompts = []

        def explain(prompt):
            prompts.append(prompt)
            targets, _ = json.JSONDecoder().raw_decode(prompt.split("\nDATA:\n", 1)[1])
            return json.dumps({"entries": [{"target": target["target"],
                "explanation": "这是已保存观点的通俗解释。", "uncertainty": "相关判断仍有局限。",
                "references": target["references"]} for target in targets]}, ensure_ascii=False)

        service = ExplanationService(store, lambda run: load_explanation_record(store, run),
            client_factory=lambda **kwargs: SimpleNamespace(get_llm=lambda: SimpleNamespace(invoke=explain)))
        try:
            service.start(run_id)
            deadline = time.monotonic() + 5
            while service.active(run_id, read_explanation_job(store, run_id).job_id) and time.monotonic() < deadline:
                time.sleep(0.01)
            view = project_report_explanation(store, run_id, service=service)
            assert view["state"] == "available", view
            expected = {"insight:" + item["insight_id"] for item in (*before["insights"], *before["focus_insights"])}
            assert set(view["entries"]) == expected
            assert len(prompts) == 1
            status = json.JSONDecoder().raw_decode(prompts[0].split("Research status: ", 1)[1])[0]
            assert status["report_status"] == ("partial" if partial else "available")
            assert status["investment_stance"] == (None if partial else "neutral")
            assert client.get(f"/api/runs/{run_id}/reader/record").json()["record"] == before
        finally:
            service.close()


def _targets(prompt):
    return json.JSONDecoder().raw_decode(prompt.split("\nDATA:\n", 1)[1])[0]


def _entry(target, explanation="这是已保存观点的通俗解释。"):
    return {"target": target["target"], "explanation": explanation, "uncertainty": "相关判断仍有局限。",
            "references": target["references"]}


def _explain(tmp_path, replies, monkeypatch=None, method=None):
    """Run one default (non-batched) job offline; replies maps each prompt to a JSON reply."""
    if method:
        monkeypatch.setattr("tradingagents.execution.report_explanation.native_structured_method",
                            lambda provider, model: method)
    # The saved focus adds a second target beside the baseline Insight.
    with workbench(tmp_path) as (client, manager, store, _calls):
        run_id = client.post("/api/runs", json={**BODY, "research_question": "核查客户风险"}).json()["run_id"]
        assert manager.wait(run_id, timeout=5).status == "completed"
        prompts, requests = [], []

        def invoke(prompt):
            prompts.append(prompt)
            return replies[len(prompts) - 1](prompt)

        def factory(**kwargs):
            requests.append(kwargs)
            return SimpleNamespace(get_llm=lambda: SimpleNamespace(invoke=invoke))

        service = ExplanationService(store, lambda run: load_explanation_record(store, run), client_factory=factory)
        try:
            service.start(run_id)
            deadline = time.monotonic() + 5
            while service.active(run_id, read_explanation_job(store, run_id).job_id) and time.monotonic() < deadline:
                time.sleep(0.01)
            return (project_report_explanation(store, run_id, service=service), read_explanation_job(store, run_id),
                    prompts, requests)
        finally:
            service.close()


def test_default_explanation_request_disables_deepseek_thinking_and_caps_output(tmp_path):
    view, job, prompts, requests = _explain(tmp_path, [
        lambda prompt: json.dumps({"entries": [_entry(t) for t in _targets(prompt)]}, ensure_ascii=False)])
    assert view["state"] == "available"
    request = requests[0]
    assert request["thinking"] == {"type": "disabled"} and "reasoning_effort" not in request
    assert request["max_tokens"] == 8192
    assert request["response_format"] == {"type": "json_object"}
    # The default job deadline is the shared five-minute explanation limit, not two minutes.
    assert 120 < request["timeout"] <= 300
    assert "Explain EVERY supplied target" in prompts[0] and "qualitative wording" in prompts[0]
    assert "one everyday sentence" in prompts[0] and "add no facts about this company" in prompts[0]
    assert "Omit" not in prompts[0] and "renders saved numbers" not in prompts[0]
    assert [a.phase for a in job.attempts] == ["main"]
    assert job.attempts[0].returned_entries == len(job.entries) and job.attempts[0].rejections == {}


def test_default_explanation_uses_provider_strict_schema(tmp_path, monkeypatch):
    _view, _job, prompts, requests = _explain(tmp_path, [
        lambda prompt: json.dumps({"entries": [_entry(t) for t in _targets(prompt)]}, ensure_ascii=False)],
        monkeypatch, method="json_schema")
    response_format = requests[0]["response_format"]
    assert response_format["type"] == "json_schema" and response_format["json_schema"]["strict"] is True
    schema = response_format["json_schema"]["schema"]
    entry = schema["$defs"]["ExplanationEntry"]
    assert entry["additionalProperties"] is False and set(entry["required"]) == set(entry["properties"])
    assert '"maxLength":' not in json.dumps(schema)


def test_default_explanation_keeps_valid_entries_and_repairs_only_rejected_targets(tmp_path):
    def main(prompt):
        targets = _targets(prompt)
        return json.dumps({"entries": [_entry(targets[0]), _entry(targets[1], "营收增长了20%，表现较好。"),
                                       {**_entry(targets[0]), "target": "insight:unknown"}]}, ensure_ascii=False)

    def repair(prompt):
        return json.dumps({"entries": [_entry(t) for t in _targets(prompt)]}, ensure_ascii=False)

    view, job, prompts, _requests = _explain(tmp_path, [main, repair])
    first = _targets(prompts[0])
    assert len(first) == 2
    assert view["state"] == "available" and set(view["entries"]) == {t["target"] for t in first}
    repaired = _targets(prompts[1])
    assert [t["target"] for t in repaired] == [t["target"] for t in first[1:]]
    rejected = json.JSONDecoder().raw_decode(prompts[1].split("Rejected: ", 1)[1])[0]
    assert rejected[0] == {"target": first[1]["target"], "reason": "numeric_literal_unbound"}
    assert len(rejected) == 1
    assert "20%" not in prompts[1]
    main_attempt, repair_attempt = job.attempts
    assert (main_attempt.phase, repair_attempt.phase) == ("main", "repair")
    assert main_attempt.returned_entries == 3
    assert main_attempt.rejections == {"numeric_literal_unbound": 1, "unknown_target": 1}
    assert repair_attempt.returned_entries == 1 and repair_attempt.rejections == {}


def test_default_explanation_saves_partial_when_repair_reply_is_invalid(tmp_path):
    def main(prompt):
        return json.dumps({"entries": [_entry(_targets(prompt)[0])]}, ensure_ascii=False)

    view, job, prompts, _requests = _explain(tmp_path, [main, lambda prompt: "not json"])
    first = _targets(prompts[0])
    rejected = json.JSONDecoder().raw_decode(prompts[1].split("Rejected: ", 1)[1])[0]
    assert rejected == [{"target": first[1]["target"], "reason": "explanation_not_returned"}]
    assert job.attempts[0].rejections == {"explanation_not_returned": 1}
    assert view["state"] == "partial" and set(view["entries"]) == {first[0]["target"]}
    assert {view["unavailable_targets"][t["target"]] for t in first[1:]} == {"response_invalid"}
    assert job.attempts[1].returned_entries == 0 and job.attempts[1].rejections == {"response_invalid": 1}


def _item(name, status):
    return SimpleNamespace(insight_id=name, status=status, source_ids=(),
                           rendered=SimpleNamespace(claim=name, reasoning="依据。", limitations="局限。"))


@pytest.mark.parametrize("batched", [False, True])
def test_explanation_targets_cover_current_insights_not_superseded_ones(batched):
    record = SimpleNamespace(
        insights=(*(_item(f"old{i}", "excluded") for i in range(40)), _item("pending", "pending"), _item("current", "accepted")),
        focus_insights=(_item("focus", "accepted"), _item("old-focus", "excluded")))
    targets, excluded = explanation_targets(record, batched=batched)
    assert list(targets) == ["insight:current", "insight:focus", "insight:pending"] and not excluded
    saved, _ = explanation_targets(record, batched=batched, policy=None)
    assert next(iter(saved)) == "insight:old0"


def test_saved_job_keeps_its_selection_and_failed_retry_uses_current_insights(tmp_path):
    with workbench(tmp_path) as (client, manager, store, _calls):
        run_id = client.post("/api/runs", json={**BODY, "research_question": "核查客户风险"}).json()["run_id"]
        assert manager.wait(run_id, timeout=5).status == "completed"
        record = load_explanation_record(store, run_id)
        # One superseded Insight ahead of the current ones, as in runs with revisions.
        old = record.insights[0].model_copy(update={"insight_id": "insight.old", "status": "excluded"})
        record = record.model_copy(update={"insights": (old, *record.insights)})

        def invoke(prompt):
            return json.dumps({"entries": [_entry(t) for t in _targets(prompt)]}, ensure_ascii=False)

        service = ExplanationService(store, lambda run: record,
            client_factory=lambda **kwargs: SimpleNamespace(get_llm=lambda: SimpleNamespace(invoke=invoke)))

        def wait():
            deadline = time.monotonic() + 5
            while service.active(run_id, read_explanation_job(store, run_id).job_id) and time.monotonic() < deadline:
                time.sleep(0.01)
            return read_explanation_job(store, run_id)

        try:
            service.start(run_id)
            job = wait()
            assert job.target_policy == TARGET_POLICY and "insight:insight.old" not in job.entries
            saved, _ = explanation_targets(record, policy=None)
            legacy = job.model_copy(update={"target_policy": None, "targets_sha256": canonical_sha256(saved),
                "target_hashes": {k: t["text_sha256"] for k, t in saved.items()}})
            save_explanation_job(store, legacy)
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr("tradingagents.web.report_explanation.load_explanation_record", lambda *a: record)
                view = project_report_explanation(store, run_id, service=service)
            assert view["state"] == "available" and set(view["entries"]) == set(job.entries)
            save_explanation_job(store, legacy.model_copy(update={"state": "failed", "entries": {}}))
            service.start(run_id, retry=True)
            retried = wait()
            assert retried.job_id != legacy.job_id and retried.target_policy == TARGET_POLICY
            assert retried.state == "available" and set(retried.entries) == set(job.entries)
        finally:
            service.close()
