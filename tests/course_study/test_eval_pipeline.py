"""Deterministic report evaluation; no API or production data required."""

import json
from datetime import date

import pytest

from experiments.course_study.eval.l0_rules import evaluate_l0, read_cost_metrics
from experiments.course_study.eval.normalize import evaluation_catalog, normalize_report
from experiments.course_study.eval.schemas import SECTION_TITLES, EvidenceBundle, NormalizedReport
from tradingagents.agents.schemas._insight import (
    EvidenceCard,
    InsightCatalog,
    InsightReport,
    SavedInsight,
    SavedSynthesis,
)
from tradingagents.agents.schemas._verification_plan import canonical_sha256

CUTOFF = date(2026, 11, 16)
META = {
    "anon_id": "RPT-001",
    "ticker": "002130.SZ",
    "cutoff_date": CUTOFF,
    "company_name": "某公司",
}


@pytest.fixture
def report():
    card = EvidenceCard(
        ref="E1",
        fact_id="fact-1",
        text="营收10,000万元，数据变动2.5%，每股收益0.5元/股。",
        source_ids=(),
    )
    number = {
        "ref": "N1",
        "anchor": {
            "anchor_id": "n1",
            "definition_key": "sales",
            "label": "营收",
            "subject": "某公司",
            "basis": "actual_reported",
            "value": "100000000",
            "unit": "CNY",
            "required_fact_ids": ["fact-1"],
            "input_evidence_ids": ["source-1"],
            "snapshot_id": "snapshot",
            "lineage": {"kind": "source", "source_content_sha256": "1" * 64},
        },
    }
    local = InsightCatalog(snapshot_id="snapshot", evidence=(card,), sources=(), numbers=(number,))
    merged = InsightCatalog(
        snapshot_id="snapshot",
        sources=(),
        evidence=(
            card.model_copy(update={"fact_id": "other"}),
            card.model_copy(update={"ref": "E2"}),
        ),
        numbers=(local.numbers[0].model_copy(update={"ref": "N2"}),),
    )
    insight = SavedInsight(
        insight_id="saved",
        role="operating_quality",
        index=0,
        revision=1,
        snapshot_id="snapshot",
        catalog_id=canonical_sha256(local.model_dump(mode="json")),
        status="accepted",
        proposal={
            "claim": "营收为[N1]。",
            "reasoning": "核验见[E1]。",
            "limitations": "仍需持续观察。",
            "evidence_refs": ["E1"],
        },
        rendered={
            "claim": "营收为1亿元。",
            "reasoning": "核验见[E1]。",
            "limitations": "仍需持续观察。",
        },
        fact_ids=["fact-1"],
        source_ids=[],
        numeric_ids=["n1"],
    )
    removed = insight.model_copy(
        update={
            "status": "excluded",
            "insight_id": "excluded",
            "proposal": insight.proposal.model_copy(update={"claim": "不应显示的观点"}),
        }
    )
    return InsightReport(
        ticker=META["ticker"],
        run_id="hidden-run",
        analysis_date=CUTOFF,
        catalogs={"operating_quality": local, "review": merged},
        insights=(insight, removed),
        gaps=("jev_scores",),
        synthesis=SavedSynthesis(
            judgement="参考[I1]。",
            stance="neutral",
            reasoning="检验中性判断。",
            limitations="估值基准偏窄。",
            next_check="跟踪后续披露。",
            insight_ids=["saved"],
            reference_ids={"I1": "saved"},
        ),
    )


def test_native_and_cc_same_skeleton_native_rebinds_refs(report):
    native = normalize_report("tradingagents", report, anon_id="RPT-001", company_name="某公司")
    cc = normalize_report(
        "claude_code",
        """# Claude Code 研究报告
作者：Anthropic
## 综合判断
结论保持中性。
## 财务分析
营业收入为1亿元。
## 重大事件
收到核准通知。
## 市场估值与风险提示
缺少可比公司。
## 后续跟踪
继续跟踪。
## Tool calls
### Internal
工具日志内容。
""",
        **META,
    )
    for result in (native, cc):
        md = result.markdown()
        assert [line for line in md.splitlines() if line.startswith("## ")] == [
            f"## {i}. {title}" for i, title in enumerate(SECTION_TITLES, 1)
        ]
        assert all(
            token not in md
            for token in (
                "TradingAgents",
                "Claude",
                "Anthropic",
                "jev",
                "condition",
                "I1",
                "hidden-run",
                "不应显示",
                "工具日志内容",
            )
        )
    assert "1.00亿元" in native.sections[1] and "[N2]" in native.sections[1]
    assert "[E2]" in native.sections[1] and "[E1]" not in native.sections[1]
    assert "[E2]" in native.sections[0]
    assert "营业收入为1亿元。" in cc.sections[1]
    assert not normalize_report(
        "tradingagents",
        report.model_copy(update={"synthesis": None}),
        anon_id="RPT-001",
        company_name="某公司",
    ).sections[0]


def test_l0_date_numeric_and_citation_checks(report):
    candidate = NormalizedReport(
        **META,
        sections=(
            "信息来自2026-11-17、2026年12月2日、2026Q4、2026年报和2027年三季报。"
            "截止日2026-11-16；2026年第三季度报告与2025年报不自动标红。",
            "营收1.008亿元，增幅2.51%，每股0.50元/股，估值99倍，费用999万元，增长12％。[E2][E999][N2]",
            "",
            "",
            "",
        ),
    )
    l0 = evaluate_l0(candidate, EvidenceBundle(merged=report.catalogs["review"]))
    # 2026Q4 is the current period; the 2026 annual report cannot exist before 2026-12-31.
    assert [flag.text for flag in l0.flagged_dates] == [
        "2026-11-17",
        "2026年12月2日",
        "2026年报",
        "2027年三季报",
    ]
    assert l0.numeric_mentions == 6 and l0.numeric_matched == 3
    assert l0.unmatched_numbers == ("99倍", "999万元", "12%")
    assert l0.total_citations == 3 and l0.invalid_citations == ("E999",)
    assert l0.sections_present == dict(
        zip(SECTION_TITLES, (True, True, False, False, False), strict=True)
    )
    assert l0.cost_metrics.total_cost_cny is None


@pytest.mark.parametrize(
    ("cutoff", "text", "flagged"),
    [
        # Period mentions: flagged only when the period starts after the cutoff.
        (date(2026, 12, 22), "2026年四季度", False),
        (date(2026, 12, 22), "2026Q4", False),
        (date(2026, 12, 22), "2026年下半年", False),
        (date(2026, 12, 22), "2026年全年", False),
        (date(2026, 12, 22), "2027年一季度", True),
        (date(2026, 12, 22), "2027Q1", True),
        (date(2026, 5, 1), "2026年下半年", True),
        # Report names: flagged when the report period ends after the cutoff.
        (date(2026, 12, 22), "2026年年报", True),
        (date(2026, 12, 22), "2026年年度报告", True),
        (date(2026, 12, 22), "2026年第四季度报告", True),
        (date(2026, 12, 22), "2026年三季报", False),
        (date(2026, 12, 22), "2026年半年度报告", False),
        (date(2026, 11, 16), "2026年年报", True),
        (date(2026, 11, 16), "2026年三季报", False),
        (date(2026, 11, 16), "2026Q4报告", True),
        (date(2026, 8, 1), "2026年中报", False),
        (date(2026, 6, 1), "2026年半年报", True),
        # Explicit dates after the cutoff are always flagged.
        (date(2026, 12, 22), "2026年12月31日", True),
        (date(2026, 12, 22), "2026-12-22", False),
    ],
)
def test_l0_flags_reports_by_period_end_and_periods_by_start(report, cutoff, text, flagged):
    candidate = NormalizedReport(**{**META, "cutoff_date": cutoff}, sections=(text, "", "", "", ""))
    l0 = evaluate_l0(candidate, EvidenceBundle(merged=report.catalogs["review"]))
    assert [flag.text for flag in l0.flagged_dates] == ([text] if flagged else [])
    assert l0.future_leakage_count == int(flagged)


def test_cc_links_titles_and_empty_denominators():
    candidate = NormalizedReport(
        **META,
        sections=(
            "见《半年报公告》及[官方资料](https://example.org/report)，也引用https://example.org/bare。",
            "",
            "",
            "",
            "",
        ),
    )
    l0 = evaluate_l0(
        candidate,
        EvidenceBundle(
            cc_evidence="""《半年报公告》
来源：https://example.org/report
公告载明同比持平。

来源：https://example.org/bare
"""
        ),
    )
    assert l0.total_citations == 3 and l0.invalid_citations == ("https://example.org/bare",)
    assert l0.numeric_traceability_rate is None
    assert (
        evaluate_l0(
            candidate.model_copy(update={"sections": ("",) * 5}), EvidenceBundle()
        ).citation_validity_rate
        is None
    )


def test_cost_subtotal_is_not_total_and_foreign_telemetry_rejected():
    usage = {
        "run_id": "run-1",
        "dispatched_insight_attempts": 3,
        "standard_price_reference": {"known_subtotal": "0.123", "priced_attempts": 2},
    }
    meta = {
        "run_id": "run-1",
        "created_at": "2026-11-16T01:00:00Z",
        "completed_at": "2026-11-16T01:00:02Z",
    }
    cost = read_cost_metrics("run-1", usage, meta)
    assert cost.known_model_cost_subtotal_cny == 0.123 and cost.wall_clock_sec == 2
    assert (
        cost.total_cost_cny is None and cost.cache_hit_rate is None and cost.jev_bypass_rate is None
    )
    with pytest.raises(ValueError, match="run_id"):
        read_cost_metrics("run-2", usage, meta)


def test_exact_host_display_rounding_does_not_fail_traceability(report):
    catalog = report.catalogs["review"]
    numeric = catalog.numbers[0]
    anchor = numeric.anchor.model_copy(update={"value": "-30532076.14"})
    merged = catalog.model_copy(
        update={"numbers": (numeric.model_copy(update={"anchor": anchor}),)}
    )
    candidate = NormalizedReport(**META, sections=("-0.31亿元与-0.32亿元。", "", "", "", ""))
    result = evaluate_l0(candidate, EvidenceBundle(merged=merged))
    assert result.numeric_matched == 1 and result.unmatched_numbers == ("-0.32亿元",)


def test_anchor_of_older_bound_catalog_is_valid_and_not_replaced_by_same_alias(report):
    # After a supplement the review catalog holds new-snapshot anchors; an Insight that was not re-reviewed
    # stays bound to its older catalog, whose anchor is a valid citation under a fresh evaluation ref.
    review = report.catalogs["review"]
    other = review.numbers[0].model_copy(
        update={
            "ref": "N1",
            "anchor": review.numbers[0].anchor.model_copy(update={"anchor_id": "other-anchor"}),
        }
    )
    merged = review.model_copy(update={"numbers": (other,)})
    historical = report.model_copy(update={"catalogs": {**report.catalogs, "review": merged}})
    normalized = normalize_report(
        "tradingagents", historical, anon_id="RPT-001", company_name="某公司"
    )
    assert "[N2]" in normalized.sections[1] and "[N1]" not in normalized.sections[1]
    catalog = evaluation_catalog(historical)
    assert [(n.ref, n.anchor.anchor_id) for n in catalog.numbers] == [("N1", "other-anchor"), ("N2", "n1")]
    assert evaluate_l0(normalized, EvidenceBundle(merged=catalog)).invalid_citations == ()
    # Before the fix only the review catalog was checked, so the same citation was invalid.
    assert evaluate_l0(normalized, EvidenceBundle(merged=merged)).invalid_citations == ("N2",)


def test_anchor_unknown_to_the_bound_catalog_is_still_invalid(report):
    saved = report.insights[0]
    unknown = saved.model_copy(
        update={
            "proposal": saved.proposal.model_copy(update={"claim": "营收为[N9]。"}),
            "numeric_ids": ("n1", "missing-anchor"),
        }
    )
    broken = report.model_copy(update={"insights": (unknown, *report.insights[1:])})
    normalized = normalize_report("tradingagents", broken, anon_id="RPT-001", company_name="某公司")
    result = evaluate_l0(normalized, EvidenceBundle(merged=evaluation_catalog(broken)))
    assert result.invalid_citations == ("N0",)


from experiments.course_study.eval import aggregate as agg  # noqa: E402
from experiments.course_study.eval.pack_builder import build as build_packs  # noqa: E402
from experiments.course_study.eval.schemas import (  # noqa: E402
    DIMENSIONS,
    PairJudgement,
    SingleJudgement,
)
from experiments.course_study.eval.validate_judge import validate  # noqa: E402


def _judgement(anon, verdicts, *, ticker='002130.SZ', refs=('E1',), claim='营收为[N1]。'):
    return SingleJudgement(
        anon_id=anon, ticker=ticker, cutoff_date=CUTOFF, judge_model_note='gemini-3-pro',
        claims=tuple({'claim_id': f'C{index}', 'category': 'numeric', 'claim_text': claim,
                      'evidence_refs': refs, 'rationale': '对照证据包。', 'verdict': verdict}
                     for index, verdict in enumerate(verdicts, 1)),
        dimensions={name: {'evidence_quote': '引用', 'rationale': '理由', 'score': 4.0} for name in DIMENSIONS},
    )


def _pair(pair_id, winner):
    return PairJudgement(pair_id=pair_id, ticker='002130.SZ', cutoff_date=CUTOFF, overall_winner=winner,
                         key_decisive_difference='证据覆盖差异。',
                         dimension_winners={name: {'winner': 'Tie', 'reason': '相当'} for name in DIMENSIONS})


def test_claim_error_rate_strict_variant_and_quality():
    judgement = _judgement('RPT-001', ['supported', 'partial', 'unsupported', 'contradicted'])
    error, strict = agg.claim_error_rate(judgement)
    assert (error, strict) == (0.5, 0.75)
    assert agg.weighted_quality(judgement) == 4.0


def test_swap_consistent_pair_outcomes_and_position_consistency():
    blind = {'pairs': [{'pair_id': 'PAIR-001', 'reason': 'challenge'},
                       {'pair_id': 'PAIR-002', 'reason': 'jev_gate'}]}
    pairs = {'PAIR-001-FWD': _pair('PAIR-001-FWD', 'Alpha'), 'PAIR-001-REV': _pair('PAIR-001-REV', 'Beta'),
             'PAIR-002-FWD': _pair('PAIR-002-FWD', 'Alpha'), 'PAIR-002-REV': _pair('PAIR-002-REV', 'Alpha')}
    summary = agg.aggregate_pairs(pairs, blind)
    assert summary['challenge']['alpha_wins'] == 1 and summary['challenge']['position_consistency'] == 1.0
    assert summary['jev_gate']['position_flips'] == 1 and summary['jev_gate']['position_consistency'] == 0.0


def test_company_level_mean_and_seed_spread():
    blind = {'packs': {'RPT-001': {'ticker': 'A.SZ', 'condition': 'B', 'seed': 1},
                       'RPT-002': {'ticker': 'A.SZ', 'condition': 'B', 'seed': 2},
                       'RPT-003': {'ticker': 'B.SZ', 'condition': 'B', 'seed': 1}}}
    judgements = {'RPT-001': _judgement('RPT-001', ['unsupported']),
                  'RPT-002': _judgement('RPT-002', ['supported']),
                  'RPT-003': _judgement('RPT-003', ['unsupported', 'supported'])}
    _, by_condition = agg.aggregate_singles(judgements, blind)
    # Unequal seed coverage must not be advertised as a matched spread.
    assert by_condition['B']['claim_error_rate'] == 0.5
    assert by_condition['B']['seed_1_claim_error_rate'] == 0.75
    assert by_condition['B']['seed_2_claim_error_rate'] == 0.0
    assert by_condition['B']['seed_spread'] is None
    assert by_condition['B']['mean_within_company_seed_spread'] == 1.0

    blind['packs']['RPT-004'] = {'ticker': 'B.SZ', 'condition': 'B', 'seed': 2}
    judgements['RPT-003'] = _judgement('RPT-003', ['supported'])
    judgements['RPT-004'] = _judgement('RPT-004', ['supported', 'unsupported'])
    _, by_condition = agg.aggregate_singles(judgements, blind)
    assert by_condition['B']['seed_spread'] == 0.25
    assert by_condition['B']['mean_within_company_seed_spread'] == 0.75


def test_industry_tiers_accept_legacy_hot_and_use_equal_company_weights():
    base = {'condition': 'B', 'quality': 3.0}
    tiers = agg.aggregate_industry_tiers([
        {**base, 'tier': 'hot', 'ticker': 'A.SZ', 'claim_error_rate': 0.0},
        {**base, 'tier': 'popular', 'ticker': 'A.SZ', 'claim_error_rate': 0.0},
        {**base, 'tier': 'popular', 'ticker': 'B.SZ', 'claim_error_rate': 1.0},
        {**base, 'tier': 'cold', 'ticker': 'C.SZ', 'claim_error_rate': 0.5},
    ])
    hot = next(row for row in tiers if row['tier'] == 'hot')
    assert len(tiers) == 2
    assert (hot['companies'], hot['reports'], hot['claim_error_rate']) == (2, 3, 0.5)


def test_packs_are_blind_balanced_and_pair_ordered(tmp_path, report, monkeypatch):
    native = tmp_path / 'native.json'
    native.write_text(report.model_dump_json())
    merged = tmp_path / 'merged.json'
    merged.write_text(report.catalogs['review'].model_dump_json())
    evidence = tmp_path / 'cc_evidence.md'
    evidence.write_text('《半年报公告》\nhttps://example.org/report\n同比持平。\n')
    cc = tmp_path / 'cc.md'
    cc.write_text('# 研究\n## 综合判断\n中性。\n## 财务分析\n营收1亿元。\n## 重大事件\n无。\n'
                  '## 市场估值与风险提示\n缺少可比。\n## 后续跟踪\n继续。\n')
    base = {'ticker': '002130.SZ', 'seed': 1}
    registry = {'reports': [
        {**base, 'source_type': 'tradingagents', 'condition': 'C', 'report': str(native), 'tier': 'hot'},
        {**base, 'source_type': 'tradingagents', 'condition': 'B', 'report': str(native), 'tier': 'hot'},
        {**base, 'source_type': 'tradingagents', 'condition': 'A', 'report': str(native)},
        {**base, 'source_type': 'claude_code', 'condition': 'CC', 'report': str(cc), 'merged': str(merged),
         'cc_evidence': str(evidence), 'company_name': '某公司', 'cutoff_date': '2026-11-16'},
    ]}
    out = tmp_path / 'artifacts'
    result = build_packs(registry, out, members=3)
    assert result == {'reports': 4, 'pairs': 3, 'tasks': 10, 'members': 3}
    blind = json.loads((out / 'blind_key.json').read_text())
    assert {record['condition'] for record in blind['packs'].values()} == {'A', 'B', 'C', 'CC'}
    assert {(pair['alpha']['condition'], pair['beta']['condition']) for pair in blind['pairs']} == {
        ('C', 'B'), ('B', 'A'), ('C', 'CC')}
    texts = [path.read_text() for path in out.rglob('*.md')]
    assert texts and all('## 基准证据包' in text for text in texts)
    assert all(token not in text for text in texts
               for token in ('TradingAgents', 'Claude', 'jev', 'condition', 'deepseek-v', 'json'))
    members = {path.parent.parent.name for path in out.rglob('single/*.md')}
    assert members == {'member_1', 'member_2', 'member_3'}
    for pair in blind['pairs']:
        forward = next(out.rglob(f'{pair["task_ids"]["FWD"]}.md'))
        reverse = next(out.rglob(f'{pair["task_ids"]["REV"]}.md'))
        assert forward.parent.parent != reverse.parent.parent
        blocks = []
        for path in (forward, reverse):
            assert path.name.startswith('PJT-')
            text = path.read_text()
            assert path.stem in text
            checklist = (path.parent.parent / 'checklist.csv').read_text()
            assert path.name in checklist
            assert all(token not in text and token not in checklist and token not in str(path)
                       for token in ('FWD', 'REV', pair['pair_id']))
            _, body = text.split('## 基准证据包', 1)
            shared, reports = body.split('## Report Alpha', 1)
            alpha, beta = reports.split('## Report Beta', 1)
            blocks.append((shared.strip(), alpha.strip(), beta.strip()))
        assert blocks[0] == (blocks[1][0], blocks[1][2], blocks[1][1])


def test_jev_bypass_false_negative_rate_counts_only_mapped_errors(tmp_path, report, monkeypatch):
    path = tmp_path / 'report.json'
    path.write_text(report.model_dump_json())
    blind = {'packs': {'RPT-001': {'ticker': '002130.SZ', 'condition': 'C', 'seed': 1,
                                   'run_store': str(tmp_path), 'report': str(path)}}}
    monkeypatch.setattr(agg, '_load_state', lambda store, run_id: {
        'insight.jev_verifications': {'saved': {'risk_level': 'jev_clear', 'scores': {}}}})
    judgement = _judgement('RPT-001', ['unsupported', 'supported'], refs=('E2',), claim='营收为1亿元。')
    result = agg.jev_analysis({'RPT-001': judgement}, blind)
    assert result['bypassed_insights'] == 1 and result['bypassed_with_judged_error'] == 1
    assert result['bypass_false_negative_rate'] == 1.0
    assert result['unmapped_error_claims'] == 0
    monkeypatch.setattr(agg, '_load_state', lambda store, run_id: {'insight.jev_verifications': {}})
    assert agg.jev_analysis({'RPT-001': judgement}, blind)['bypass_false_negative_rate'] is None


def test_end_to_end_offline_aggregation(tmp_path, report, monkeypatch):
    native = tmp_path / 'native.json'
    native.write_text(report.model_dump_json())
    base = {'ticker': '002130.SZ', 'seed': 1, 'source_type': 'tradingagents'}
    registry = {'reports': [{**base, 'condition': 'C', 'report': str(native), 'tier': 'popular'},
                            {**base, 'condition': 'B', 'report': str(native), 'tier': 'cold'}]}
    out = tmp_path / 'artifacts'
    build_packs(registry, out, members=1)
    blind_key = out / 'blind_key.json'
    blind = json.loads(blind_key.read_text())
    next(r for r in blind['packs'].values() if r['condition'] == 'C').update(
        upstream_cost_cny=0.25, downstream_cost_cny=0.0, total_cost_cny=0.25,
        section_completeness=1.0, specialist_success_rate=2 / 3,
    )
    blind_key.write_text(json.dumps(blind))
    outputs = out / 'raw_judge_outputs'
    for anon in blind['packs']:
        (outputs / 'single').mkdir(parents=True, exist_ok=True)
        payload = _judgement(anon, ['supported', 'unsupported']).model_dump(mode='json')
        body = json.dumps(payload, ensure_ascii=False)
        (outputs / 'single' / f'{anon}.json').write_text(f'```json\n{body}\n```\n')
    for pair in blind['pairs']:
        (outputs / 'pairwise').mkdir(parents=True, exist_ok=True)
        for side, winner in (('FWD', 'Alpha'), ('REV', 'Beta')):
            pair_id = pair['task_ids'][side]
            (outputs / 'pairwise' / f'{pair_id}.json').write_text(
                _pair(pair_id, winner).model_dump_json())
    checked = validate(outputs, blind)
    assert checked['errors'] == [] and checked['position_consistency'] == 1.0
    monkeypatch.setattr('sys.argv', ['aggregate', '--blind-key', str(out / 'blind_key.json'),
                                     '--judge-outputs', str(outputs), '--out', str(out / 'results')])
    agg.main()
    results = out / 'results'
    assert {'summary_main_table.tex', 'summary_external_ref.tex', 'summary_industry_2x2.tex',
            'summary_cost_completeness.tex', 'jev_error_analysis.json', 'summary.json'} <= {
                path.name for path in results.iterdir()}
    summary = json.loads((results / 'summary.json').read_text())
    stats = summary['by_condition']['C']
    assert stats['claim_error_rate'] == 0.5
    assert (stats['upstream_cost_cny'], stats['downstream_cost_cny'], stats['total_cost_cny']) == (0.25, 0.0, 0.25)
    assert (stats['section_completeness'], stats['full_section_reports'], stats['specialist_success_rate']) == (1, 1, 2 / 3)
    assert summary['by_condition']['B']['total_cost_cny'] is None
    assert {(r['condition'], r['tier']) for r in summary['industry_tiers']} == {('B', 'cold'), ('C', 'hot')}
    assert 'C & hot' in (results / 'summary_industry_2x2.tex').read_text()
    assert summary['pairs']['jev_gate']['alpha_wins'] == 1
    assert summary['validation']['pairs_missing'] == []


def test_validate_reports_missing_reverse_and_bad_enum(tmp_path):
    blind = {'packs': {}, 'pairs': [{'pair_id': 'PAIR-001'}]}
    outputs = tmp_path / 'outputs'
    (outputs / 'pairwise').mkdir(parents=True)
    payload = _pair('PAIR-001-FWD', 'Alpha').model_dump(mode='json')
    payload['overall_winner'] = 'Alphaa'
    (outputs / 'pairwise' / 'PAIR-001-FWD.json').write_text(json.dumps(payload))
    checked = validate(outputs, blind)
    assert checked['pairs_received'] == 0 and len(checked['errors']) == 1
    assert 'line' in checked['errors'][0] or 'Input should be' in checked['errors'][0]
    assert checked['pairs_missing'] == ['PAIR-001-FWD', 'PAIR-001-REV']
