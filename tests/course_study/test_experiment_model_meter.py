from functools import partial
from threading import BoundedSemaphore
from types import SimpleNamespace

import pytest

from experiments.course_study.runners.experiment_model_meter import (
    ModelMeterStop,
    RateCeiling,
    metered_model_request,
)
from experiments.course_study.runners.rehearsal_budget import RehearsalBudget
from tradingagents.execution.model_request import invoke_model_request

MODEL = 'deepseek-v4.1-flash-1017'
RATES = {MODEL: RateCeiling(1000, 100, 20, 100)}  # 3 fen hold; valid fixture returns a 1 fen charge.


@pytest.fixture
def run_call(tmp_path, monkeypatch):
    monkeypatch.delenv('TRADINGAGENTS_LLM_BACKEND_URL', raising=False)
    path = tmp_path / 'batch.sqlite'
    events = []

    def go(run='run1', logical='insight.challenge.main', *, usage=True, **config):
        budget = RehearsalBudget(path, total_fen=4, per_run_fen=3)

        def transport(_prompt):
            events.append('transport')
            return SimpleNamespace(usage_metadata={'input_tokens': 100, 'output_tokens': 30} if usage else {})

        def client_factory(**kwargs):
            assert kwargs['max_retries'] == 0
            return SimpleNamespace(get_llm=lambda: SimpleNamespace(invoke=transport))

        meter = partial(metered_model_request, budget, RATES)
        return meter(run, logical, invoke_model_request, config={
            'llm_provider': 'bailian', 'llm_max_retries': 0, 'llm_max_tokens': 100, **config,
        }, model=MODEL, task='native.challenge', prompt='test body', client_factory=client_factory,
            slots=BoundedSemaphore(), ensure_active=lambda: 10, cancelled=lambda: False, deadline=lambda: 10,
            dispatch=lambda: events.append('native_dispatch'),
            on_usage=lambda _receipt: events.append('usage'),
            on_error=lambda _category, exc: pytest.fail(str(exc)))

    return go, events


def test_real_dispatch_boundary_checked_before_transport_including_repair(run_call):
    go, events = run_call
    go()
    assert events == ['native_dispatch', 'transport', 'usage']
    with pytest.raises(ModelMeterStop, match='duplicate dispatch'):
        go()
    with pytest.raises(ModelMeterStop, match='budget exceeded'):
        go(logical='insight.challenge.repair')
    assert events.count('transport') == 1
    go(run='run2')  # Settlement freed the unused reservation; the batch still has 3 fen left.
    assert events.count('transport') == 2


def test_unknown_charge_is_retained_across_reopen_and_blocks_other_runs(run_call):
    go, events = run_call
    with pytest.raises(ModelMeterStop, match='reservation retained'):
        go(usage=False)
    with pytest.raises(ModelMeterStop, match='unresolved charge'):
        go(run='run2')
    assert events == ['native_dispatch', 'transport']


@pytest.mark.parametrize('bad', [{'llm_max_retries': 1}, {'llm_max_tokens': 101}, {'backend_url': 'https://example.com'}])
def test_unpriced_or_unbounded_configuration_is_rejected_without_transport(run_call, bad):
    go, events = run_call
    with pytest.raises(ModelMeterStop, match='unpriced'):
        go(**bad)
    assert not events
