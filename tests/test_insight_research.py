"""Saved Insight pipeline exercises real compilation with deterministic callers."""

import json
from datetime import date

import pytest

from tests.test_insight_protocol import catalog, proposal
from tests.v9_fixtures import journal_setup as setup
from tradingagents.execution.insight_model import InsightUnavailable
from tradingagents.graph.insight_research import run_insight_research


def execute(journal, respond):
    return run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ',
        analysis_date=date(2026, 10, 28), catalogs={'operating_quality': catalog()},
        caller=respond, journal=journal, ensure_active=lambda: None)


def response(stage, context, *, phase='main'):
    if stage == 'operating_quality':
        return {'insights': [proposal()]}
    if stage == 'challenge':
        return {'reviews': [{'target': 'I1', 'concern': None, 'reasoning': '已审阅，未发现额外有效反证。', 'evidence_refs': []}]}
    if stage == 'synthesis':
        return {'judgement': '依据现有研究作有边界的判断。', 'stance': 'favorable',
            'insight_refs': ['I1'], 'reasoning': '客户依赖需要持续关注 [I1]。',
            'limitations': '尚缺少后续订单变化和完整估值材料。', 'next_check': '核查后续客户披露。'}
    raise AssertionError(stage)


def test_valid_pipeline_rates_without_legacy_valuation_anchor_and_replays(tmp_path):
    _, journal, _ = setup(tmp_path)
    report = execute(journal, response)
    assert report.schema_version == 'insight-research-v1'
    assert report.synthesis.stance == 'favorable'
    assert report.reviews[0].status == 'no_counterevidence'
    assert len(report.insights) == 1
    assert execute(journal, lambda *a, **k: (_ for _ in ()).throw(AssertionError('replay called model'))) == report


def test_synthesis_repair_names_the_rejected_reference_format(tmp_path):
    _, journal, _ = setup(tmp_path)
    # Runs saved before drop-unknown-v1 repair any unknown citation.
    del journal.state['identity']['synthesis_reference_policy']
    contexts = []

    def respond(stage, context, *, phase='main'):
        if stage == 'challenge':
            return response(stage, context, phase=phase)
        if stage == 'synthesis':
            contexts.append((phase, context))
            citation = '[E1]' if phase == 'main' else '[I1]'
            return {'judgement': f'依据{citation}作有边界的判断。', 'stance': 'neutral',
                    'insight_refs': ['I1'], 'reasoning': f'依据 {citation}。',
                    'limitations': '材料有限。', 'next_check': '跟踪披露。'}
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert report.synthesis is not None
    assert [phase for phase, _ in contexts] == ['main', 'repair']
    repair = contexts[1][1]
    assert repair['issues'] == ['reference_unknown']
    assert '[I1]' in repair['instruction'] and '不得引用原始证据' in repair['instruction']


def test_unrepaired_synthesis_records_the_rejected_issues(tmp_path):
    _, journal, _ = setup(tmp_path)
    del journal.state['identity']['synthesis_reference_policy']

    def respond(stage, context, *, phase='main'):
        if stage == 'synthesis':
            return {'judgement': '依据[E1]作判断。', 'stance': 'neutral', 'insight_refs': ['I1'],
                    'reasoning': '依据 [E1]。', 'limitations': '材料有限。', 'next_check': '跟踪披露。'}
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert report.synthesis is None and 'synthesis_unavailable' in report.gaps
    assert journal.state['insight.diagnostics.synthesis'] == ['reference_unknown']
    assert journal.state['insight.failure_reason.synthesis'] == 'reference_unknown:1'
    # The rejected model output of both phases is kept for diagnosis.
    assert journal.state['insight.raw.synthesis.main']['judgement'] == '依据[E1]作判断。'
    assert journal.state['insight.raw.synthesis.repair']['reasoning'] == '依据 [E1]。'


def test_unknown_synthesis_citations_are_dropped_when_a_valid_insight_remains(tmp_path):
    _, journal, _ = setup(tmp_path)
    phases = []

    def respond(stage, context, *, phase='main'):
        if stage == 'synthesis':
            phases.append(phase)
            return {'judgement': '依据[E1]与[I1]作判断。', 'stance': 'neutral', 'insight_refs': ['I1', 'E1', 'I7'],
                    'reasoning': '依据 [I1]、[N2]。', 'limitations': '材料有限 [I7]。', 'next_check': '跟踪披露。'}
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert phases == ['main']
    synthesis = report.synthesis
    assert synthesis.dropped_refs == ('E1', 'I7', 'N2')
    assert (synthesis.judgement, synthesis.reasoning, synthesis.limitations) == ('依据与[I1]作判断。', '依据 [I1]、。', '材料有限 。')
    assert synthesis.insight_ids == (report.insights[0].insight_id,)
    assert report.stages['synthesis'] == 'completed' and 'synthesis_unavailable' not in report.gaps
    assert journal.state['insight.diagnostics.synthesis'] == ['reference_unknown_dropped']
    assert 'insight.raw.synthesis.main' not in journal.state
    from tradingagents.research.insight_report import insight_markdown
    assert '注：综合中有 3 个无效引用编号已移除。' in insight_markdown(report)
    # The saved text replays without the removed citations.
    assert execute(journal, lambda *a, **k: (_ for _ in ()).throw(AssertionError('replay called model'))) == report


@pytest.mark.parametrize('refs, dropped', [(['[I1]'], ()), (['[I1]', '[I999]'], ('I999',))])
def test_bracketed_synthesis_insight_refs_are_valid_citations(tmp_path, refs, dropped):
    _, journal, _ = setup(tmp_path)
    phases = []

    def respond(stage, context, *, phase='main'):
        value = response(stage, context, phase=phase)
        if stage == 'synthesis':
            phases.append(phase)
            value['insight_refs'] = refs
        return value

    report = execute(journal, respond)
    assert phases == ['main']
    assert report.synthesis.dropped_refs == dropped
    assert report.synthesis.insight_ids == (report.insights[0].insight_id,)


def test_synthesis_without_a_valid_insight_after_dropping_still_fails(tmp_path):
    _, journal, _ = setup(tmp_path)
    phases = []

    def respond(stage, context, *, phase='main'):
        if stage == 'synthesis':
            phases.append(phase)
            return {'judgement': '依据[E1]作判断。', 'stance': 'neutral', 'insight_refs': ['E1'],
                    'reasoning': '依据 [E1]。', 'limitations': '材料有限。', 'next_check': '跟踪披露。'}
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert phases == ['main', 'repair']
    assert report.synthesis is None and report.stages['synthesis'] == 'failed'
    assert journal.state['insight.diagnostics.synthesis'] == ['evidence_missing', 'reference_unknown']
    assert journal.state['insight.raw.synthesis.repair']['insight_refs'] == ['E1']


def test_dropping_does_not_relax_other_synthesis_defects(tmp_path):
    _, journal, _ = setup(tmp_path)

    def respond(stage, context, *, phase='main'):
        if stage == 'synthesis':
            return {'judgement': '营收增长 25% [I1][E1]。', 'stance': 'neutral', 'insight_refs': ['I1'],
                    'reasoning': '依据 [I1]。', 'limitations': '材料有限。', 'next_check': '跟踪披露。'}
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert report.synthesis is None
    assert journal.state['insight.diagnostics.synthesis'] == ['numeric_literal_unbound', 'reference_unknown']


def test_truncated_specialist_is_not_resent_in_a_repair_round(tmp_path):
    _, journal, _ = setup(tmp_path)
    seen = []

    def respond(stage, context, *, phase='main'):
        seen.append((stage, phase))
        if stage == 'operating_quality':
            raise InsightUnavailable('response_output_limit')
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert ('operating_quality', 'repair') not in seen
    assert report.stages['operating_quality'] == 'failed'
    assert 'operating_quality_output_limit' in report.gaps
    assert journal.state['insight.failure_reason.operating_quality'] == 'no_items:1 main:response_output_limit'


def test_only_failed_items_are_repaired_and_accepted_item_is_immutable(tmp_path):
    _, journal, _ = setup(tmp_path)
    seen = []

    def respond(stage, context, *, phase='main'):
        seen.append((stage, phase))
        if stage == 'operating_quality':
            if phase == 'main':
                return {'insights': [proposal(), proposal(claim='毛利率变化', evidence_refs=['E999']),
                    proposal(claim='现金流变化', evidence_refs=['E998'])]}
            tasks = context['repair_items']
            assert [t['proposal']['claim'] for t in tasks] == ['毛利率变化', '现金流变化']
            assert [t['issues'] for t in tasks] == [['reference_unknown'], ['reference_unknown']]
            # Both drafts still cite [E1]; the scoped repair keeps that card and its passage.
            assert [card['ref'] for card in context['evidence']] == ['E1']
            assert 'source_passages' in context
            return {'repairs': [{'target': 2, 'proposal': proposal(claim='现金流变化')},
                {'target': 1, 'proposal': proposal(claim='毛利率变化')}]}
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert [i.proposal.claim for i in report.insights] == [proposal()['claim'], '毛利率变化', '现金流变化']
    assert [i.index for i in report.insights] == [0, 1, 2]
    assert seen.count(('operating_quality', 'repair')) == 1


def test_specialist_repair_only_scopes_a_schema_error_with_verified_references(tmp_path):
    _, journal, _ = setup(tmp_path)
    draft = proposal(evidence_refs=[], reasoning='已披露数据为 [N1]。')

    def respond(stage, context, *, phase='main'):
        if stage == 'operating_quality' and phase == 'main':
            return {'insights': [{**draft, 'unexpected_field': '不要重复发送'}]}
        if stage == 'operating_quality':
            assert [e['ref'] for e in context['evidence']] == ['E1']
            assert [n['ref'] for n in context['numbers']] == ['N1']
            assert 'source_passages' not in context
            assert context['repair_items'][0]['proposal'] == draft
            return {'repairs': [{'target': 0, 'proposal': draft}]}
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert report.insights[0].status == 'accepted'
    assert report.insights[0].numeric_ids == ('num.a',)


def test_repair_preserves_the_original_draft_even_if_it_lacks_a_required_field(tmp_path):
    _, journal, _ = setup(tmp_path)
    draft = {'claim': '毛利率下降', 'evidence_refs': ['E1'], 'reasoning': '依据 E1。'}

    def respond(stage, context, *, phase='main'):
        if stage == 'operating_quality':
            if phase == 'main':
                return {'insights': [draft]}
            assert context['repair_items'] == [{'target': 0, 'proposal': draft,
                'issues': ['insight_schema_invalid'], 'fields': ['limitations']}]
            return {'repairs': [{'target': 0, 'proposal': proposal(**draft)}]}
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert report.insights[0].status == 'accepted'
    assert report.insights[0].proposal.claim == '毛利率下降'


@pytest.mark.parametrize('extra, accepted', [({'search_requests': []}, True), ({'unexpected': []}, False)])
def test_repair_reply_may_carry_empty_request_lists(tmp_path, extra, accepted):
    _, journal, _ = setup(tmp_path)

    def respond(stage, context, *, phase='main'):
        if stage == 'operating_quality':
            return ({'insights': [proposal(evidence_refs=['E999'])]} if phase == 'main'
                    else {'repairs': [{'target': 0, 'proposal': proposal()}], **extra})
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert (report.insights[0].status == 'accepted') is accepted


def test_bracketed_targets_are_read_as_their_alias_and_duplicates_still_conflict(tmp_path):
    def run(path, reply_targets):
        _, journal, _ = setup(path)

        def respond(stage, context, *, phase='main'):
            if stage == 'challenge':
                return {'reviews': [{'target': '[I1]', 'concern': '存在替代解释。', 'reasoning': '需要核实。', 'evidence_refs': ['[E1]']}]}
            if stage == 'response_operating_quality':
                return {'responses': [{'target': target, 'action': 'maintain', 'reasoning': '研究回应。',
                                       'evidence_refs': [], 'replacement': None} for target in reply_targets]}
            return response(stage, context, phase=phase)
        return execute(journal, respond)

    report = run(tmp_path / 'one', ['[I1]'])
    assert report.reviews[0].status == 'challenged' and len(report.responses) == 1
    assert run(tmp_path / 'two', ['[I1]', 'I1']).responses == ()


def test_ambiguous_alias_range_is_repaired_without_changing_other_findings(tmp_path):
    _, journal, _ = setup(tmp_path)

    def respond(stage, context, *, phase='main'):
        if stage == 'operating_quality':
            if phase == 'main':
                return {'insights': [proposal(reasoning='依据 E2-N1。'), proposal(reasoning='依据 E2-E3。')]}
            assert [item['target'] for item in context['repair_items']] == [0]
            return {'repairs': [{'target': 0, 'proposal': None}]}
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert [item.index for item in report.insights] == [1]
    assert report.insights[0].proposal.reasoning == '依据 [E2]、[E3]。'
    assert 'operating_quality_partial' in report.gaps


def scoped_catalog():
    base = catalog()
    texts = {'E1': '客户集中度较高', 'E2': '毛利率下降明显'}
    return base.model_copy(update={'evidence': tuple(card.model_copy(update={'text': texts.get(card.ref, '其他无关披露')})
                                                     for card in base.evidence)})


def repair_run(tmp_path, *, old_identity=False, main, repairs, base=None):
    _, journal, _ = setup(tmp_path)
    if old_identity:
        del journal.state['identity']['insight_repair_policy']
    contexts = {}

    def respond(stage, context, *, phase='main'):
        if stage == 'operating_quality':
            contexts[phase] = context
            return {'insights': main} if phase == 'main' else {'repairs': repairs}
        return response(stage, context, phase=phase)

    report = run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ',
        analysis_date=date(2026, 10, 28), catalogs={'operating_quality': base or scoped_catalog()},
        caller=respond, journal=journal, ensure_active=lambda: None)
    return report, contexts


def test_reference_defect_repair_sees_only_scoped_cards_and_validates_against_the_full_catalog(tmp_path):
    main = [proposal(), proposal(claim='毛利率变化', evidence_refs=['E999'], reasoning='毛利率下降 [E1]。'),
            proposal(claim='客户集中', evidence_refs=['E998'])]
    # E7 is outside the repair view but is a valid card of the role catalog.
    repairs = [{'target': 1, 'proposal': proposal(claim='毛利率变化', evidence_refs=['E7'], reasoning='依据 [E7]。')},
               {'target': 2, 'proposal': proposal(claim='客户集中', evidence_refs=['E999'])}]
    report, scoped = repair_run(tmp_path / 'new', main=main, repairs=repairs)
    old_report, full = repair_run(tmp_path / 'old', old_identity=True, main=main, repairs=repairs)

    assert [card['ref'] for card in scoped['repair']['evidence']] == ['E1', 'E2']
    assert [n['ref'] for n in scoped['repair']['numbers']] == ['N1']
    assert scoped['repair']['search_requests_allowed'] is False
    assert [task['target'] for task in scoped['repair']['repair_items']] == [1, 2]
    assert full['repair'] == {**full['main'], 'repair_items': scoped['repair']['repair_items']}
    assert len(json.dumps(scoped['repair'], ensure_ascii=False)) < len(json.dumps(full['repair'], ensure_ascii=False))
    for saved in (report, old_report):
        assert [(i.index, i.status) for i in saved.insights] == [(0, 'accepted'), (1, 'accepted'), (2, 'pending')]
        assert saved.insights[1].fact_ids == ('fact-7',)
    assert report.insights[0] == old_report.insights[0]


def test_unscopable_repair_keeps_the_full_role_context(tmp_path):
    main = [proposal(claim='毛利率变化', evidence_refs=['E999'], reasoning='毛利率下降 [E1]。'),
            {'claim': '毛利率下降', 'evidence_refs': ['E2'], 'reasoning': '依据 E2。'}]
    _, contexts = repair_run(tmp_path / 'mixed', main=main, repairs=[])
    assert contexts['repair'] == {**contexts['main'], 'repair_items': contexts['repair']['repair_items']}
    # Nothing cited or related to anchor the draft: an empty view could not repair it.
    unanchored = [proposal(claim='未知事项', evidence_refs=['E999'], reasoning='尚待核实。')]
    _, contexts = repair_run(tmp_path / 'empty', main=unanchored, repairs=[])
    assert contexts['repair'] == {**contexts['main'], 'repair_items': contexts['repair']['repair_items']}


def test_old_identity_resumes_its_saved_full_repair_prompt(tmp_path):
    from tradingagents.agents.schemas._verification_plan import canonical_sha256
    from tradingagents.runtime.research_checkpoint import ResearchCheckpointConflict
    _, journal, _ = setup(tmp_path)
    del journal.state['identity']['insight_repair_policy']
    main = [proposal(), proposal(claim='毛利率变化', evidence_refs=['E999'], reasoning='毛利率下降 [E1]。')]

    class Interrupted(Exception):
        pass

    def respond(stage, context, *, phase='main', crash=False):
        # Mirror InsightModelCaller: the saved prompt digest must match on resume.
        if stage == 'operating_quality' and phase == 'repair':
            key, digest = 'insight.operating_quality.repair.prompt', canonical_sha256(context)
            if journal.state.get(key, digest) != digest:
                raise ResearchCheckpointConflict('insight prompt changed')
            journal.put(key, digest)
            if crash:
                raise Interrupted
            return {'repairs': [{'target': 1, 'proposal': proposal(claim='毛利率变化')}]}
        if stage == 'operating_quality':
            return {'insights': main}
        return response(stage, context, phase=phase)

    def run(caller):
        return run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ',
            analysis_date=date(2026, 10, 28), catalogs={'operating_quality': scoped_catalog()},
            caller=caller, journal=journal, ensure_active=lambda: None)

    with pytest.raises(Interrupted):
        run(lambda *args, **kwargs: respond(*args, **kwargs, crash=True))
    journal.state['identity']['insight_repair_policy'] = 'scoped-repair-v1'
    with pytest.raises(ResearchCheckpointConflict):
        run(respond)
    del journal.state['identity']['insight_repair_policy']
    report = run(respond)
    assert [i.status for i in report.insights] == ['accepted', 'accepted']


def test_invalid_synthesis_keeps_specialist_findings_without_default_rating(tmp_path):
    _, journal, _ = setup(tmp_path)

    def respond(stage, context, *, phase='main'):
        value = response(stage, context, phase=phase)
        if stage == 'synthesis':
            value['insight_refs'] = ['I999']
            value['reasoning'] = '客户依赖需要持续关注。'
        return value

    report = execute(journal, respond)
    assert report.synthesis is None
    assert report.insights[0].status == 'accepted'
    assert 'synthesis_unavailable' in report.gaps


def test_withdrawn_insight_cannot_support_synthesis(tmp_path):
    _, journal, _ = setup(tmp_path)

    def respond(stage, context, *, phase='main'):
        if stage == 'challenge':
            return {'reviews': [{'target': 'I1', 'concern': '该推断也有其他解释。',
                'reasoning': '没有订单期限资料。', 'evidence_refs': []}]}
        if stage == 'response_operating_quality':
            return {'responses': [{'target': 'I1', 'action': 'withdraw', 'reasoning': '撤回该推断。',
                'evidence_refs': [], 'replacement': None}]}
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert report.insights[0].status == 'excluded'
    assert report.synthesis is None
    assert report.responses[0].action == 'withdraw'


def test_empty_review_is_unreviewed_not_no_counterevidence(tmp_path):
    _, journal, _ = setup(tmp_path)

    def respond(stage, context, *, phase='main'):
        return {'reviews': []} if stage == 'challenge' else response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert report.reviews[0].status == 'unreviewed'
    assert 'unreviewed_insights' in report.gaps


@pytest.mark.parametrize('jev_enabled', [False, True])
def test_cross_specialist_aliases_and_review_targets_are_explicit(tmp_path, jev_enabled):
    _, journal, _ = setup(tmp_path)
    journal.state['identity']['jev_verification_enabled'] = jev_enabled
    base = catalog()
    second = base.model_copy(update={'evidence': (base.evidence[1].model_copy(update={'ref': 'E1'}),), 'numbers': ()})
    first = base.model_copy(update={'evidence': (base.evidence[0],), 'numbers': ()})
    jev_states = []

    def verify(_id, state, _questions):
        jev_states.append(state)
        return {'evidence_sufficient': 0.5, 'reasoning_sound': 0.5}, {}

    def respond(stage, context, *, phase='main'):
        if stage in {'operating_quality', 'event_context'}:
            return {'insights': [proposal(reasoning='依据 E1。')]}
        if stage == 'challenge' and phase == 'repair':
            assert [item['ref'] for item in context['insights']] == ['I1']
            return {'reviews': []}
        if stage == 'challenge':
            assert context['insights'][1]['reasoning'] == '依据 [E2]。'
            assert context['insights'][1]['evidence_refs'] == ['E2']
            return {'reviews': [{'target': 'I2', 'concern': '存在替代解释。', 'reasoning': '需要核实。', 'evidence_refs': []}]}
        if stage == 'response_event_context':
            target, = context['insights']
            assert target['ref'] == 'I2'
            review, = context['reviews']
            assert review['target_ref'] == target['ref']
            return {'responses': [{'target': 'I2', 'action': 'maintain', 'reasoning': '保留有边界的判断。', 'evidence_refs': [], 'replacement': None}]}
        assert context['insights'][1]['insight_id'] == context['responses'][0]['target_id']
        assert context['insights'][1]['reasoning'] == '依据 [E2]。'
        return response(stage, context, phase=phase)

    respond.call_jev_verification = verify
    run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ', analysis_date=date(2026, 10, 28),
        catalogs={'operating_quality': first, 'event_context': second}, caller=respond,
        journal=journal, ensure_active=lambda: None)
    if jev_enabled:
        assert jev_states[1]['insight']['reasoning'] == '依据 [E2]。'
        assert [card['ref'] for card in jev_states[1]['cited_evidence']] == ['E2']
    else:
        assert jev_states == []


def test_saved_synthesis_text_is_replayed_on_read_and_resume(tmp_path):
    import pytest

    from tradingagents.research.insight_report import parse_insight_report
    _, journal, _ = setup(tmp_path)
    value = execute(journal, response).model_dump(mode='json')
    value['synthesis']['reasoning'] = '利润999亿元 [I999]，因此有利。'
    with pytest.raises(ValueError):
        parse_insight_report(value)
    journal.put('insight.report', value)
    with pytest.raises(ValueError):
        execute(journal, response)


def test_search_requests_revise_affected_role_and_resume_without_resending(tmp_path):
    from tradingagents.research.insight_report import parse_insight_report
    _, journal, _ = setup(tmp_path)
    searched = []
    base = catalog()
    updated = base.model_copy(update={'snapshot_id': 'snapshot-b', 'numbers': (),
        'evidence': (*base.evidence, base.evidence[0].model_copy(update={'ref': 'E9', 'fact_id': 'new-fact'}))})
    updated = updated.model_copy(update={'evidence': tuple(
        e.model_copy(update={'ref': 'E2' if e.ref == 'E1' else 'E1' if e.ref == 'E2' else e.ref})
        for e in updated.evidence)})

    def supplement(requests, round_id):
        searched.append(requests)
        assert requests == {'operating_quality': ('客户订单是否变化',)}
        return {'catalogs': {'operating_quality': updated}, 'affected_roles': ['operating_quality'], 'gaps': []}

    def respond(stage, context, *, phase='main'):
        if stage == 'operating_quality':
            if phase == 'supplement_1':
                assert context['search_requests_allowed'] is True
                assert context['previous_findings'][0]['reasoning'] == '公司仍有客户依赖 [E2]。'
                return {'insights': [proposal(claim='补证后修正判断。', evidence_refs=['E9'], reasoning='新证据改变判断 [E9]。')],
                    'search_requests': []}
            return {'insights': [proposal()], 'search_requests': ['客户订单是否变化', ' 客户订单是否变化 ']}
        return response(stage, context, phase=phase)

    kwargs = {'run_id': journal.observer.run_id, 'ticker': '002130.SZ', 'analysis_date': date(2026, 10, 28),
        'catalogs': {'operating_quality': base}, 'caller': respond, 'journal': journal, 'ensure_active': lambda: None, 'supplement': supplement}
    report = run_insight_research(**kwargs)
    assert len(searched) == 1
    assert [i.status for i in report.insights] == ['excluded', 'accepted']
    assert report.synthesis.insight_ids == (report.insights[-1].insight_id,)
    assert parse_insight_report(report.model_dump(mode='json')) == report
    assert run_insight_research(**kwargs) == report
    assert len(searched) == 1


def test_capability_requests_run_without_web_search_and_resume_without_resending(tmp_path):
    from tradingagents.research.insight_report import parse_insight_report
    _, journal, _ = setup(tmp_path)
    called = []
    base = catalog()
    updated = base.model_copy(update={'snapshot_id': 'snapshot-cap', 'numbers': (),
        'evidence': (*base.evidence, base.evidence[0].model_copy(update={'ref': 'E9', 'fact_id': 'cap-fact'}))})
    cards = [{'id': 'shareholder_count', 'title': '股东户数', 'solves': '户数变化',
              'not_for': '定价', 'inputs': {'query': '留空'}, 'cost': 'low'}]

    def capability(requests, round_id):
        called.append((round_id, requests))
        assert list(requests) == ['operating_quality']
        assert requests['operating_quality'][0]['capability_id'] == 'shareholder_count'
        return {'catalogs': {'operating_quality': updated}, 'affected_roles': ['operating_quality'], 'gaps': []}

    def respond(stage, context, *, phase='main'):
        if stage == 'operating_quality':
            assert 'capability_catalog' in context
            assert context['capability_catalog'][0]['id'] == 'shareholder_count'
            if phase == 'supplement_1':
                assert context['search_requests_allowed'] is False
                return {'insights': [proposal(claim='按户数补证后修正。', evidence_refs=['E9'],
                    reasoning='新材料改变判断 [E9]。')], 'search_requests': [], 'capability_requests': []}
            return {'insights': [proposal()], 'search_requests': [],
                'capability_requests': [{'capability_id': 'shareholder_count', 'query': '',
                    'gap_reason': '缺近一年股东户数'}]}
        if stage == 'challenge':
            assert 'capability_catalog' not in context
        return response(stage, context, phase=phase)

    kwargs = {'run_id': journal.observer.run_id, 'ticker': '002130.SZ', 'analysis_date': date(2026, 10, 28),
        'catalogs': {'operating_quality': base}, 'caller': respond, 'journal': journal,
        'ensure_active': lambda: None, 'capability': capability,
        'capability_catalog': {'operating_quality': cards}}
    report = run_insight_research(**kwargs)
    assert len(called) == 1
    assert [i.status for i in report.insights] == ['excluded', 'accepted']
    assert report.synthesis.insight_ids == (report.insights[-1].insight_id,)
    assert parse_insight_report(report.model_dump(mode='json')) == report
    assert run_insight_research(**kwargs) == report
    assert len(called) == 1


def test_capability_runs_before_web_search_in_same_round(tmp_path):
    _, journal, _ = setup(tmp_path)
    order = []
    base = catalog()
    updated = base.model_copy(update={'snapshot_id': 'snapshot-both', 'numbers': ()})

    def capability(requests, round_id):
        order.append(('capability', round_id))
        return {'catalogs': {'operating_quality': updated}, 'affected_roles': ['operating_quality'], 'gaps': []}

    def supplement(requests, round_id):
        order.append(('search', round_id))
        return {'catalogs': {'operating_quality': updated}, 'affected_roles': ['operating_quality'], 'gaps': []}

    def respond(stage, context, *, phase='main'):
        if stage == 'operating_quality' and phase == 'main':
            return {'insights': [proposal()], 'search_requests': ['客户订单是否变化'],
                'capability_requests': [{'capability_id': 'shareholder_count', 'query': '',
                    'gap_reason': '缺户数'}]}
        if stage == 'operating_quality':
            return {'insights': [proposal(claim='已更新')], 'search_requests': [], 'capability_requests': []}
        return response(stage, context, phase=phase)

    run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ', analysis_date=date(2026, 10, 28),
        catalogs={'operating_quality': base}, caller=respond, journal=journal, ensure_active=lambda: None,
        supplement=supplement, capability=capability,
        capability_catalog={'operating_quality': [{'id': 'shareholder_count'}]})
    assert order[:2] == [('capability', 1), ('search', 1)]


def test_prompt_keeps_all_facts_but_retrieves_bounded_original_passages():
    import hashlib

    from tradingagents.graph.insight_research import catalog_prompt
    base = catalog()
    text = '客户订单发生变化。' * 2000
    content = base.sources[0].content.model_copy(update={'text': text, 'content_sha256': hashlib.sha256(text.encode()).hexdigest()})
    base = base.model_copy(update={'sources': (base.sources[0].model_copy(update={'content': content}),)})
    value = catalog_prompt(base, query='客户订单')
    assert len(value['evidence']) == len(base.evidence)
    assert 'content' not in value['sources'][0]
    assert 0 < len(value['source_passages']) <= 8
    for passage in value['source_passages']:
        assert passage['text'] == text[passage['start']:passage['end']]
        assert len(passage['text']) <= 1200


def test_focus_runs_after_synthesis_without_changing_baseline(tmp_path):
    _, journal, _ = setup(tmp_path)
    order = []
    def respond(stage, context, *, phase='main'):
        order.append(stage)
        if stage == 'focus_response':
            assert context['question'] == '如何理解客户风险'
            return {'insights': [proposal(claim='针对客户风险的补充解释。')], 'search_requests': []}
        assert 'question' not in context
        return response(stage, context, phase=phase)
    report = run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ', analysis_date=date(2026, 10, 28),
        catalogs={'operating_quality': catalog()}, caller=respond, journal=journal, ensure_active=lambda: None,
        focus_question='如何理解客户风险')
    assert order[-2:] == ['synthesis', 'focus_response']
    assert report.focus_insights[0].role == 'focus_response'
    assert report.focus_insights[0].insight_id not in report.synthesis.insight_ids


def test_optional_explanation_targets_use_only_saved_insights(tmp_path):
    from tradingagents.research.report_explanation import (
        explanation_targets,
    )
    _, journal, _ = setup(tmp_path)
    report = execute(journal, response)
    targets, excluded = explanation_targets(report, batched=True)
    key = 'insight:' + report.insights[0].insight_id
    assert report.insights[0].rendered.reasoning in targets[key]['text']
    assert set(targets[key]['references']) == set(report.insights[0].source_ids)
    assert not excluded


def test_conflicting_duplicate_replies_do_not_choose_a_version(tmp_path):
    _, journal, _ = setup(tmp_path)
    def respond(stage, context, *, phase='main'):
        if stage == 'challenge':
            return {'reviews': [{'target': 'I1', 'concern': '存在替代解释。', 'reasoning': '需要核实。', 'evidence_refs': []}]}
        if stage == 'response_operating_quality':
            return {'responses': [{'target': 'I1', 'action': action, 'reasoning': '研究回应。', 'evidence_refs': [], 'replacement': None}
                                  for action in ('withdraw', 'maintain')]}
        return response(stage, context, phase=phase)
    report = execute(journal, respond)
    assert report.responses == ()
    assert report.insights[0].status == 'accepted'
    assert 'response_operating_quality_unresolved' in report.gaps
    assert journal.state['insight.failure_reason.response_operating_quality'] == 'unanswered:1 duplicate_target:2'


def test_failed_stage_cause_reads_in_the_audit_process():
    from tradingagents.web.insight_process import failure_diagnostic
    diagnostic = failure_diagnostic('market_context', 'pending_items:7 numeric_literal_unbound:7')
    assert diagnostic.stage == 'market_context' and diagnostic.category == 'insight_stage_failed'
    assert diagnostic.safe_message == ('本环节未形成可采用的结果：待验证观点（7 次）；正文直接写入未绑定数值（7 次）。'
                                       '代码：pending_items:7 numeric_literal_unbound:7')


def test_saved_review_text_is_revalidated(tmp_path):
    import pytest

    from tradingagents.research.insight_report import parse_insight_report
    _, journal, _ = setup(tmp_path)
    value = execute(journal, response).model_dump(mode='json')
    value['reviews'][0]['reasoning'] = '收入999亿元。'
    with pytest.raises(ValueError):
        parse_insight_report(value)


def test_no_qualified_facts_preserves_empty_report_without_calling_focus(tmp_path):
    _, journal, _ = setup(tmp_path)
    empty = catalog().model_copy(update={'evidence': (), 'numbers': (), 'sources': ()})
    def forbidden(*args, **kwargs):
        raise AssertionError('No qualified input: model must not be called')
    result = run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ', analysis_date=date(2026, 10, 28),
        catalogs={'operating_quality': empty}, caller=forbidden, journal=journal, ensure_active=lambda: None,
        focus_question='核查客户风险')
    assert result.synthesis is None
    assert result.focus_insights == ()
    assert 'focus_unavailable' in result.gaps


def test_basic_company_facts_survive_when_all_agent_outputs_fail(tmp_path):
    from tradingagents.agents.schemas._company_basics import CompanyBasicFieldV1, CompanyBasicsV1
    _, journal, _ = setup(tmp_path)
    basics = CompanyBasicsV1(company_name='合成测试公司', introduction=(CompanyBasicFieldV1(label='主营业务', claim_id='fact-1'),))
    result = run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ', analysis_date=date(2026, 10, 28),
        catalogs={'operating_quality': catalog()}, caller=lambda *a, **k: {}, journal=journal, ensure_active=lambda: None,
        company_basics=basics, foundation_catalog=catalog())
    assert result.synthesis is None and not result.insights
    assert result.company_basics == basics
    assert any(e.fact_id == 'fact-1' for c in result.catalogs.values() for e in c.evidence)


def test_supplement_can_follow_new_gaps_but_stops_at_three_rounds(tmp_path):
    _, journal, _ = setup(tmp_path)
    rounds = []
    def supplement(requests, round_id):
        rounds.append(round_id)
        updated = catalog().model_copy(update={'snapshot_id': f'snapshot-{round_id}', 'numbers': ()})
        return {'catalogs': {'operating_quality': updated}, 'affected_roles': ['operating_quality'], 'gaps': []}
    def respond(stage, context, *, phase='main'):
        if stage == 'operating_quality':
            return {'insights': [proposal()], 'search_requests': ['新资料问题' + phase]}
        return response(stage, context, phase=phase)
    report = run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ', analysis_date=date(2026, 10, 28),
        catalogs={'operating_quality': catalog()}, caller=respond, journal=journal, ensure_active=lambda: None, supplement=supplement)
    assert rounds == [1, 2, 3]
    assert 'search_requests_remaining' in report.gaps
    assert len([i for i in report.insights if i.status == 'accepted']) == 1


def test_challenge_rejections_are_recorded_with_safe_reason_codes(tmp_path):
    _, journal, _ = setup(tmp_path)

    def respond(stage, context, *, phase='main'):
        if stage == 'operating_quality' and phase == 'main':
            return {'insights': [proposal(), proposal(claim='第二观点需要核查。', evidence_refs=['E1'])]}
        if stage == 'operating_quality':
            return {'insights': [proposal(claim='第二观点需要核查。', evidence_refs=['E1'])]}
        if stage == 'challenge' and phase == 'repair':
            return {'reviews': []}
        if stage == 'challenge':
            return {'reviews': [
                {'target': 'I1', 'concern': None, 'reasoning': '已审阅，未发现额外有效反证。', 'evidence_refs': []},
                {'target': 'I2', 'concern': None, 'reasoning': '收入增长 10% 需要关注。', 'evidence_refs': []},
                {'target': 'I9', 'concern': None, 'reasoning': '越界目标。', 'evidence_refs': []},
            ]}
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    diagnostics = journal.state['insight.diagnostics.challenge']
    codes = [item['code'] for item in diagnostics]
    assert 'numeric_literal_unbound' in codes
    assert 'target_unknown' in codes
    assert 'repair_unresolved' in codes
    assert [review.status for review in report.reviews] == ['no_counterevidence', 'unreviewed']
    assert 'unreviewed_insights' in report.gaps


def test_challenge_reviews_are_repaired_once_for_failed_targets(tmp_path):
    _, journal, _ = setup(tmp_path)
    seen = []

    def respond(stage, context, *, phase='main'):
        seen.append((stage, phase))
        if stage == 'operating_quality' and phase == 'main':
            return {'insights': [proposal(), proposal(claim='第二观点需要核查。', evidence_refs=['E1'])]}
        if stage == 'operating_quality':
            return {'insights': [proposal(claim='第二观点需要核查。', evidence_refs=['E1'])]}
        if stage == 'challenge' and phase == 'main':
            return {'reviews': [
                {'target': 'I1', 'concern': None, 'reasoning': '已审阅，未发现额外有效反证。', 'evidence_refs': []},
                {'target': 'I2', 'concern': None, 'reasoning': '收入增长 10% 需要关注。', 'evidence_refs': []},
            ]}
        if stage == 'challenge':
            assert context['repair_targets'] == ['I2']
            assert 'instruction' in context and 'Arabic digit' in context['instruction']
            assert any(item.get('code') == 'numeric_literal_unbound' for item in context['issues'])
            return {'reviews': [
                {'target': 'I2', 'concern': '客户集中度需要复核。', 'reasoning': '需要复核客户依赖是否改善 [E1]。', 'evidence_refs': ['E1']},
            ]}
        if stage.startswith('response_'):
            return {'responses': [{'target': 'I2', 'action': 'maintain', 'reasoning': '维持现有观点 [E1]。',
                                   'evidence_refs': ['E1'], 'replacement': None}]}
        return response(stage, context, phase=phase)

    report = execute(journal, respond)
    assert seen.count(('challenge', 'repair')) == 1
    assert [review.status for review in report.reviews] == ['no_counterevidence', 'challenged']
    assert report.stages['challenge'] == 'completed'
    assert 'unreviewed_insights' not in report.gaps
    diagnostics = journal.state['insight.diagnostics.challenge']
    assert any(item['target'] == 'I2' and item['code'] == 'numeric_literal_unbound' for item in diagnostics)
    assert not any(item.get('code') == 'repair_unresolved' for item in diagnostics)
    assert execute(journal, lambda *a, **k: (_ for _ in ()).throw(AssertionError('replay called model'))) == report


class JevCaller:
    """Stage caller that also answers the Jev verification stage."""

    def __init__(self, result):
        self.result, self.stages, self.jev_calls = result, [], []

    def __call__(self, stage, context, *, phase='main'):
        self.stages.append((stage, phase))
        return response(stage, context, phase=phase)

    def call_jev_verification(self, insight_id, insight_state, questions):
        self.jev_calls.append((insight_id, insight_state, questions))
        if isinstance(self.result, Exception):
            raise self.result
        scores = {key: 0.0 for key in questions if key.startswith('conflict_')}
        scores.update(self.result)
        return scores, {'id': 'gen-test', 'model': 'typesafe/jev-1.14',
            'provider': 'TypeSafe', 'usage': {'input_tokens': 100}}


def jev_report(journal, caller):
    return run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ',
        analysis_date=date(2026, 10, 28), catalogs={'operating_quality': catalog()},
        caller=caller, journal=journal, ensure_active=lambda: None)


def test_jev_verification_is_skipped_unless_enabled(tmp_path):
    _, journal, _ = setup(tmp_path)
    caller = JevCaller({'evidence_sufficient': 0.95, 'reasoning_sound': 0.95})
    report = jev_report(journal, caller)
    assert caller.jev_calls == []
    assert report.stages['jev_verify'] == 'skipped'
    assert [review.status for review in report.reviews] == ['no_counterevidence']
    assert ('challenge', 'main') in caller.stages


def install_study_gate(journal):
    """Product runs freeze no gate; a study freezes the (empty) qualification registry."""
    from tradingagents.research.jev_gate import PROTOCOL
    return journal.state['identity'].setdefault(
        'jev_gate', {'version': 'qualified-v1', 'protocol': PROTOCOL, 'profiles': [], 'study_digest': None})


def qualify_fixture(journal):
    from dataclasses import asdict

    from tradingagents.research.jev_gate import Qualification
    gate = install_study_gate(journal)
    gate['profiles'] = [asdict(Qualification('typesafe/jev-1.14', 'TypeSafe',
        journal.state['identity']['insight_context_policy'], 126, gate['protocol'], 0.9, 0.7, 'fixture-only'))]


def test_study_gate_reviews_an_unqualified_snapshot(tmp_path):
    _, journal, _ = setup(tmp_path)
    install_study_gate(journal)
    journal.state['identity']['jev_verification_enabled'] = True
    caller = JevCaller({'evidence_sufficient': 1, 'reasoning_sound': 1})
    report = jev_report(journal, caller)
    assert report.stages['challenge'] == 'completed' and caller.jev_calls
    saved, = journal.state['insight.jev_verifications'].values()
    assert saved['gate_reason'] == 'unqualified_snapshot' and saved['risk_level'] == 'jev_uncertain'


def test_clear_jev_scores_verify_the_insight_without_challenge(tmp_path):
    _, journal, _ = setup(tmp_path)
    qualify_fixture(journal)
    journal.state['identity']['jev_verification_enabled'] = True
    caller = JevCaller({'evidence_sufficient': 0.93, 'reasoning_sound': 0.91})
    report = jev_report(journal, caller)
    assert report.stages['jev_verify'] == 'completed'
    assert ('challenge', 'main') not in caller.stages
    review, = report.reviews
    assert review.status == 'verified' and review.note is None
    assert review.jev_scores == {'evidence_sufficient': 0.93, 'reasoning_sound': 0.91}
    assert review.jev_meta is not None and review.jev_meta.model == 'typesafe/jev-1.14'
    insight_id, state, questions = caller.jev_calls[0]
    assert insight_id == review.target_id and state['insight']['claim'] == proposal()['claim']
    assert {'evidence_sufficient', 'reasoning_sound'} <= set(questions)


def test_failed_jev_verification_does_not_fall_back_to_challenge(tmp_path):
    _, journal, _ = setup(tmp_path)
    journal.state['identity']['jev_verification_enabled'] = True
    caller = JevCaller(InsightUnavailable('jev_unavailable'))
    report = jev_report(journal, caller)
    assert ('challenge', 'main') not in caller.stages
    review, = report.reviews
    assert review.status == 'failed' and review.jev_scores is None
    assert f'jev_failed:{review.target_id}' in report.gaps and 'unreviewed_insights' in report.gaps
    assert journal.state['insight.diagnostics.jev'] == [{'insight_id': review.target_id, 'error': 'jev_unavailable'}]


def test_required_jev_failure_stops_before_challenge_and_synthesis(tmp_path):
    _, journal, _ = setup(tmp_path)
    journal.state['identity']['jev_verification_enabled'] = True
    journal.state['identity']['config']['jev_fallback_model'] = 'typesafe/jev-1.14'
    caller = JevCaller(InsightUnavailable('no_decision_model_available'))
    with pytest.raises(InsightUnavailable, match='no_decision_model_available'):
        jev_report(journal, caller)
    assert {stage for stage, _ in caller.stages} == {'operating_quality'}
    assert 'insight.synthesis' not in journal.state


def test_challenge_omits_unrelated_evidence_and_rejects_its_references(tmp_path):
    _, journal, _ = setup(tmp_path)
    journal.state['identity']['config']['insight_review_policy'] = 'targeted-v1'
    base = catalog()
    extra = base.evidence[0].model_copy(update={
        'ref': 'E3', 'fact_id': 'zzz-unrelated', 'text': '苹果橙子香蕉'})
    expanded = base.model_copy(update={'evidence': (*base.evidence, extra)})
    contexts = []

    def respond(stage, context, *, phase='main'):
        if stage == 'challenge':
            contexts.append(context)
            return {'reviews': [{'target': 'I1', 'concern': '存在反证。', 'reasoning': '见 E3。',
                                 'evidence_refs': ['E3']}]}
        return response(stage, context, phase=phase)

    report = run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ',
        analysis_date=date(2026, 10, 28), catalogs={'operating_quality': expanded},
        caller=respond, journal=journal, ensure_active=lambda: None)
    assert 'E3' not in {card['ref'] for card in contexts[0]['evidence']}
    assert report.reviews[0].status == 'unreviewed'


def test_resume_finalizes_saved_decision_stage_without_calling_again(tmp_path):
    _, journal, _ = setup(tmp_path)
    qualify_fixture(journal)
    journal.state['identity']['jev_verification_enabled'] = True
    journal.state['identity']['config']['insight_review_policy'] = 'targeted-v1'
    caller = JevCaller({'evidence_sufficient': 0.96, 'reasoning_sound': 0.96})

    def interrupt_after_verification(stage, status):
        if (stage, status) == ('jev_verify', 'completed'):
            raise InterruptedError

    with pytest.raises(InterruptedError):
        run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ',
            analysis_date=date(2026, 10, 28), catalogs={'operating_quality': catalog()},
            caller=caller, journal=journal, ensure_active=lambda: None, on_stage=interrupt_after_verification)
    resumed = JevCaller(AssertionError('already saved'))
    report = jev_report(journal, resumed)
    assert report.stages['jev_verify'] == 'completed'
    assert report.stages['challenge'] == 'skipped'
    assert resumed.jev_calls == []


def test_large_catalog_uses_bounded_decision_request_and_allows_a_disclosed_bypass(tmp_path):
    _, journal, _ = setup(tmp_path)
    qualify_fixture(journal)
    journal.state['identity']['jev_verification_enabled'] = True
    journal.state['identity']['config']['insight_review_policy'] = 'targeted-v1'
    base = catalog()
    extra = tuple(base.evidence[0].model_copy(update={
        'ref': f'E{idx + 10}', 'fact_id': f'zzz-{idx:03d}', 'text': '苹果橙子香蕉'})
        for idx in range(128))
    expanded = base.model_copy(update={'evidence': (*base.evidence, *extra)})
    caller = JevCaller({'evidence_sufficient': 0.96, 'reasoning_sound': 0.96})
    report = run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ',
        analysis_date=date(2026, 10, 28), catalogs={'operating_quality': expanded},
        caller=caller, journal=journal, ensure_active=lambda: None)
    _, _, questions = caller.jev_calls[0]
    assert len(questions) == 128
    assert 'conflict_E1' in questions
    # Scheme A: the bounded scan may clear an Insight, and the omission stays auditable.
    saved = journal.state['insight.jev_verifications']
    verification, = saved.values()
    assert verification['risk_level'] == 'jev_clear'
    assert verification['checked'] == 126 and verification['total'] == len(expanded.evidence)
    assert verification['candidate_limit'] == 126 and verification['partial_conflict_coverage'] is True
    assert report.stages['challenge'] == 'skipped'


def test_incomplete_decision_answers_block_the_bypass(tmp_path):
    _, journal, _ = setup(tmp_path)
    qualify_fixture(journal)
    journal.state['identity']['jev_verification_enabled'] = True

    class PartialAnsweringCaller(JevCaller):
        def call_jev_verification(self, insight_id, insight_state, questions):
            self.jev_calls.append((insight_id, insight_state, questions))
            return {'evidence_sufficient': 0.97, 'reasoning_sound': 0.97}, {'id': 'partial', 'model': 'x'}

    caller = PartialAnsweringCaller({})
    report = run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ',
        analysis_date=date(2026, 10, 28), catalogs={'operating_quality': catalog()},
        caller=caller, journal=journal, ensure_active=lambda: None)
    verification, = journal.state['insight.jev_verifications'].values()
    assert verification['risk_level'] == 'jev_uncertain' and verification['answers_complete'] is False
    assert report.stages['challenge'] == 'completed'


def test_decision_candidate_limit_comes_from_the_frozen_identity(tmp_path):
    _, journal, _ = setup(tmp_path)
    journal.state['identity']['jev_verification_enabled'] = True
    journal.state['identity']['jev_candidate_limit'] = 1
    caller = JevCaller({'evidence_sufficient': 0.96, 'reasoning_sound': 0.96})
    run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ',
        analysis_date=date(2026, 10, 28), catalogs={'operating_quality': catalog()},
        caller=caller, journal=journal, ensure_active=lambda: None)
    _, _, questions = caller.jev_calls[0]
    assert len(questions) == 3
    assert sum(key.startswith('conflict_') for key in questions) == 1


def test_locked_study_rejects_different_actual_snapshot(tmp_path):
    _, journal, _ = setup(tmp_path)
    qualify_fixture(journal)
    gate = journal.state['identity']['jev_gate']
    gate['study_digest'] = 'fixture'
    gate['profiles'][0]['snapshot'] = 'different-snapshot'
    journal.state['identity']['jev_verification_enabled'] = True
    caller = JevCaller({'evidence_sufficient': 1, 'reasoning_sound': 1})
    with pytest.raises(InsightUnavailable, match='study_snapshot_mismatch'):
        jev_report(journal, caller)
    assert ('challenge', 'main') not in caller.stages


def test_product_run_without_study_gate_bypasses_on_clear_scores(tmp_path):
    _, journal, _ = setup(tmp_path)
    assert 'jev_gate' not in journal.state['identity']
    journal.state['identity']['jev_verification_enabled'] = True
    caller = JevCaller({'evidence_sufficient': .9, 'reasoning_sound': .9})
    assert jev_report(journal, caller).reviews[0].status == 'verified'


def _supplement_run(tmp_path, *, main, update, old_identity=False):
    """One supplement round over the operating role; returns the report, model contexts and the journal."""
    _, journal, _ = setup(tmp_path)
    if old_identity:
        del journal.state['identity']['insight_revision_policy']
    base = catalog()
    updated = base.model_copy(update={'snapshot_id': 'snapshot-b', 'numbers': (),
        'evidence': (*base.evidence, base.evidence[0].model_copy(update={'ref': 'E9', 'fact_id': 'new-fact'}))})
    contexts = {}

    def respond(stage, context, *, phase='main'):
        contexts[(stage, phase)] = context
        if stage == 'operating_quality':
            if phase == 'supplement_1':
                return {'insights': update, 'search_requests': []}
            return {'insights': main, 'search_requests': ['客户订单是否变化']}
        if stage == 'challenge':
            return {'reviews': [{'target': item['ref'], 'concern': None, 'reasoning': '已审阅，未发现额外有效反证。',
                                 'evidence_refs': []} for item in context['insights']]}
        if stage == 'synthesis':
            refs = [item['ref'] for item in context['insights']]
            return {'judgement': '依据现有研究作有边界的判断。', 'stance': 'favorable', 'insight_refs': refs,
                    'reasoning': '客户依赖需要持续关注 [I1]。', 'limitations': '尚缺少后续订单变化。', 'next_check': '核查后续客户披露。'}
        raise AssertionError((stage, phase))

    report = run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ',
        analysis_date=date(2026, 10, 28), catalogs={'operating_quality': base}, caller=respond, journal=journal,
        ensure_active=lambda: None, supplement=lambda requests, round_id: {
            'catalogs': {'operating_quality': updated}, 'affected_roles': ['operating_quality'], 'gaps': []})
    return report, contexts, journal


OLD = [proposal(claim='客户依赖风险。'), proposal(claim='客户集中风险。', evidence_refs=['E2'], reasoning='集中度较高 [E2]。')]
UNBOUND = proposal(claim='补证后收入判断。', evidence_refs=['E9'], reasoning='收入增长百分之三十五，即 35%。')


def test_pending_supplement_batch_keeps_the_previous_accepted_insights(tmp_path):
    from tradingagents.research.insight_report import parse_insight_report
    report, contexts, journal = _supplement_run(tmp_path, main=OLD,
        update=[proposal(claim='补证后客户依赖仍在。', evidence_refs=['E9'], reasoning='新披露仍显示依赖 [E9]。'), UNBOUND])
    old, new = report.insights[:2], report.insights[2:]
    assert [i.status for i in old] == ['accepted', 'accepted']
    assert [i.status for i in new] == ['excluded', 'excluded']
    assert set(report.superseded_ids) == {i.insight_id for i in new}
    assert 'operating_quality_supplement_unresolved' in report.gaps
    assert report.stages['operating_quality'] == 'completed'
    assert 'insight.failure_reason.operating_quality' not in journal.state
    # Challenge and synthesis see only the effective (previous) Insights.
    assert [v['insight_id'] for v in contexts[('challenge', 'main')]['insights']] == [i.insight_id for i in old]
    assert set(report.synthesis.insight_ids) == {i.insight_id for i in old}
    assert '不少于旧观点' in contexts[('operating_quality', 'supplement_1')]['instruction']
    assert parse_insight_report(report.model_dump(mode='json')) == report


def test_accepted_supplement_batch_supersedes_the_previous_set(tmp_path):
    update = [proposal(claim='补证后客户依赖仍在。', evidence_refs=['E9'], reasoning='新披露仍显示依赖 [E9]。'),
              proposal(claim='补证后集中度下降。', evidence_refs=['E9'], reasoning='新客户出现 [E9]。'), UNBOUND]
    report, contexts, _ = _supplement_run(tmp_path, main=OLD, update=update)
    assert [i.status for i in report.insights] == ['excluded', 'excluded', 'accepted', 'accepted', 'pending']
    assert set(report.superseded_ids) == {i.insight_id for i in report.insights[:2]}
    assert set(report.synthesis.insight_ids) == {i.insight_id for i in report.insights[2:4]}


def test_old_identity_supersedes_the_role_at_once_with_its_original_prompt(tmp_path):
    report, contexts, journal = _supplement_run(tmp_path, main=OLD, update=[UNBOUND], old_identity=True)
    assert [i.status for i in report.insights] == ['excluded', 'excluded', 'pending']
    assert contexts[('operating_quality', 'supplement_1')]['instruction'] == '资料已更新。重新核查本专项观点；旧观点不会自动用于综合。'
    assert report.stages['operating_quality'] == 'failed'
    assert journal.state['insight.failure_reason.operating_quality'] == 'pending_items:1 numeric_literal_unbound:1'
    assert report.synthesis is None


def test_web_stage_projection_applies_the_retention_rule(tmp_path):
    from types import SimpleNamespace

    from tradingagents.web.insight_process import stage_report
    report, _, journal = _supplement_run(tmp_path, main=OLD, update=[UNBOUND])
    ctx = SimpleNamespace(checkpoint=journal.state, record=None, snapshot=SimpleNamespace(
        run_id=journal.observer.run_id, ticker='002130.SZ', analysis_date=report.analysis_date, metadata={}))
    staged = stage_report(ctx)
    assert [i.status for i in staged.insights] == [i.status for i in report.insights] == ['accepted', 'accepted', 'excluded']
    assert staged.superseded_ids == report.superseded_ids


def _reply_run(tmp_path, *, main_replies, repair_replies=None, old_identity=False):
    _, journal, _ = setup(tmp_path)
    if old_identity:
        del journal.state['identity']['insight_revision_policy']
    calls = []

    def respond(stage, context, *, phase='main'):
        if stage == 'operating_quality':
            return {'insights': OLD}
        if stage == 'challenge':
            return {'reviews': [{'target': target, 'concern': '仍需核验。', 'reasoning': '存在替代解释。',
                                 'evidence_refs': []} for target in ('I1', 'I2')]}
        if stage == 'response_operating_quality':
            calls.append((phase, context))
            return {'responses': main_replies if phase == 'main' else repair_replies}
        return response(stage, context, phase=phase)

    report = run_insight_research(run_id=journal.observer.run_id, ticker='002130.SZ', analysis_date=date(2026, 10, 28),
        catalogs={'operating_quality': catalog()}, caller=respond, journal=journal, ensure_active=lambda: None)
    return report, calls, journal


def reply(target, **overrides):
    return {'target': target, 'action': 'maintain', 'reasoning': '保留原先判断。',
            'evidence_refs': ['E1'], 'replacement': None, **overrides}


def test_reply_with_unbound_number_gets_one_scoped_repair(tmp_path):
    report, calls, journal = _reply_run(tmp_path, main_replies=[reply('I1'), reply('I2', reasoning='订单下降 987 亿元。')],
                                        repair_replies=[reply('I2')])
    assert [phase for phase, _ in calls] == ['main', 'repair']
    repair = calls[1][1]
    assert repair['assigned'] == ['I2'] and [i['ref'] for i in repair['insights']] == ['I2']
    assert repair['issues'] == [{'target': 'I2', 'code': 'numeric_literal_unbound'}]
    assert report.stages['response_operating_quality'] == 'completed'
    assert len(report.responses) == 2
    assert 'response_operating_quality_unresolved' not in report.gaps
    assert 'insight.failure_reason.response_operating_quality' not in journal.state


def test_unrepairable_reply_and_unanswered_target_stay_unresolved(tmp_path):
    report, calls, journal = _reply_run(tmp_path, main_replies=[reply('I2', evidence_refs=['E99999'])],
                                        repair_replies=[reply('I2', evidence_refs=['E99999'])])
    # Only the citation defect is repaired; the unanswered I1 is not retried.
    assert [phase for phase, _ in calls] == ['main', 'repair'] and calls[1][1]['assigned'] == ['I2']
    assert report.responses == ()
    assert report.stages['response_operating_quality'] == 'failed'
    assert 'response_operating_quality_unresolved' in report.gaps
    assert journal.state['insight.failure_reason.response_operating_quality'] == (
        'unanswered:2 reference_unknown:2 target_missing:1 repair_unresolved:1')


def test_reply_defect_with_fixed_target_reports_only_unresolved_causes(tmp_path):
    report, calls, journal = _reply_run(tmp_path, main_replies=[reply('I2', reasoning='订单下降 987 亿元。')],
                                        repair_replies=[reply('I2')])
    assert report.stages['response_operating_quality'] == 'failed'
    assert journal.state['insight.failure_reason.response_operating_quality'] == 'unanswered:1 target_missing:1'


def test_old_identity_reply_defect_is_not_repaired(tmp_path):
    report, calls, journal = _reply_run(tmp_path, main_replies=[reply('I1'), reply('I2', reasoning='订单下降 987 亿元。')],
                                        old_identity=True)
    assert [phase for phase, _ in calls] == ['main']
    assert journal.state['insight.failure_reason.response_operating_quality'] == 'unanswered:1 numeric_literal_unbound:1'
