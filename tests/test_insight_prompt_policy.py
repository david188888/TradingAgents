"""Prompt wording and host validation agree; saved runs keep the prompt they were created with."""
from datetime import date
from types import SimpleNamespace

import pytest

from tests.test_insight_model import caller
from tests.test_insight_protocol import catalog, compile_one
from tests.test_insight_research import response
from tests.v9_fixtures import journal_setup as setup
from tradingagents.graph.insight_research import run_insight_research
from tradingagents.research.native_versions import INSIGHT_PROMPT_POLICY

GENERIC = 'like [E1], [N1] and [I1]'
CHINESE_WORDS = 'write dates and amounts in Chinese words'


def prompt_for(tmp_path, monkeypatch, stage, phase, context, *, saved=False):
    _, journal, _ = setup(tmp_path)
    if saved:
        journal.put('identity', {k: v for k, v in journal.state['identity'].items() if k != 'insight_prompt_policy'})
    seen = []

    def invoke(**kwargs):
        kwargs['dispatch']()
        seen.append(kwargs['prompt'])
        return SimpleNamespace(content='{}')

    monkeypatch.setattr('tradingagents.execution.insight_model.invoke_model_request', invoke)
    caller(journal)(stage, context, phase=phase)
    return seen[0]


@pytest.mark.parametrize('stage, phase, context', [
    ('operating_quality', 'main', {}), ('operating_quality', 'supplement_1', {}),
    ('operating_quality', 'repair', {'repair_items': [{'target': 0}]}),
    ('challenge', 'main', {}), ('challenge', 'repair', {}),
    ('response_operating_quality', 'main', {}), ('response_operating_quality', 'repair', {}),
    ('focus_response', 'main', {}),
])
def test_new_runs_state_the_quantity_and_citation_rules(tmp_path, monkeypatch, stage, phase, context):
    prompt = prompt_for(tmp_path, monkeypatch, stage, phase, context)
    assert 'Never write a quantity yourself' in prompt and 'add no unit after it' in prompt
    assert GENERIC not in prompt and CHINESE_WORDS not in prompt
    assert ('I and S identifiers are rejected' in prompt) is not stage.startswith('response_')


@pytest.mark.parametrize('phase', ['main', 'repair'])
def test_synthesis_only_drops_the_contradicting_citation_sentence(tmp_path, monkeypatch, phase):
    sentence = 'S labels locate saved sources only; cite E references or N tokens, never S labels. '
    new = prompt_for(tmp_path / 'new', monkeypatch, 'synthesis', phase, {})
    old = prompt_for(tmp_path / 'old', monkeypatch, 'synthesis', phase, {}, saved=True)
    assert sentence in old and new == old.replace(sentence, '')


def test_saved_runs_without_the_policy_keep_the_old_wording(tmp_path, monkeypatch):
    specialist = prompt_for(tmp_path / 'a', monkeypatch, 'operating_quality', 'main', {}, saved=True)
    challenge = prompt_for(tmp_path / 'b', monkeypatch, 'challenge', 'main', {}, saved=True)
    assert GENERIC in specialist and GENERIC in challenge and CHINESE_WORDS in challenge
    assert 'Never write a quantity yourself' not in specialist + challenge


@pytest.mark.parametrize('saved', [False, True])
def test_challenge_repair_instruction_follows_the_frozen_policy(tmp_path, saved):
    _, journal, _ = setup(tmp_path)
    if saved:
        del journal.state['identity']['insight_prompt_policy']
    instructions = []

    def respond(stage, context, *, phase='main'):
        if stage == 'challenge':
            instructions.append(context.get('instruction'))
            return {'reviews': [{'target': 'I1', 'concern': None, 'reasoning': '存在三亿元差额。', 'evidence_refs': []}]}
        return response(stage, context, phase=phase)

    run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ', analysis_date=date(2026, 10, 28),
        catalogs={'operating_quality': catalog()}, caller=respond, journal=journal, ensure_active=lambda: None)
    assert instructions[0] is None
    assert ('Chinese words' in instructions[1]) is saved
    assert ('in digits or in words' in instructions[1]) is not saved


@pytest.mark.parametrize('saved', [False, True])
def test_synthesis_repair_explains_quantities_only_under_the_policy(tmp_path, saved):
    _, journal, _ = setup(tmp_path)
    if saved:
        del journal.state['identity']['insight_prompt_policy']
    instructions = []

    def respond(stage, context, *, phase='main'):
        reply = response(stage, context, phase=phase)
        if stage == 'synthesis':
            instructions.append(context.get('instruction'))
            reply = {**reply, 'reasoning': '差额为三亿元 [I1]。'}
        return reply

    run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ', analysis_date=date(2026, 10, 28),
        catalogs={'operating_quality': catalog()}, caller=respond, journal=journal, ensure_active=lambda: None)
    assert instructions[0] is None
    assert ('数字和中文写法都会被拒' in instructions[1]) is not saved


@pytest.mark.parametrize('text, issue', [
    ('差额为3亿元', 'numeric_literal_unbound'), ('差额为三亿元', 'numeric_literal_unbound'),
    ('增长百分之二十', 'numeric_literal_unbound'), ('增长两成', 'numeric_literal_unbound'),
    ('占一半', 'numeric_literal_unbound'), ('收入 [N1]亿元', 'numeric_literal_unbound'),
    ('参见 [I1]', 'reference_unknown'), ('收入 [N1]', None), ('2026年6月30日披露', None),
    ('二零二六年六月三十日披露', None), ('三季度披露', None),
])
def test_every_prompt_example_matches_the_validator(text, issue):
    assert compile_one(reasoning=text + ' [E1]。').issues == ((issue,) if issue else ())


def test_saved_identity_without_prompt_policy_resumes_unchanged(tmp_path):
    from tradingagents.execution.models import AnalysisRequest
    from tradingagents.execution.native_runner import native_identity, validate_native_resume
    from tradingagents.runtime.research_checkpoint import ResearchCheckpointConflict
    observer, journal, _ = setup(tmp_path)
    request = AnalysisRequest('002130.SZ', '2026-10-28')
    identity = native_identity(request)
    assert identity['insight_prompt_policy'] == INSIGHT_PROMPT_POLICY
    saved = {key: value for key, value in identity.items() if key != 'insight_prompt_policy'}
    journal.put('identity', saved)
    assert validate_native_resume(observer.store, observer.run_id, request) == saved
    journal.put('identity', {**identity, 'insight_prompt_policy': 'validator-aligned-prompts-v0'})
    with pytest.raises(ResearchCheckpointConflict):
        validate_native_resume(observer.store, observer.run_id, request)
    course = AnalysisRequest('002130.SZ', '2026-10-28', effective_config={
        'course_archived_evidence_only': True, 'evidence_search_enabled': False})
    assert 'insight_prompt_policy' not in native_identity(course)
