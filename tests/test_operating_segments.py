"""operating-segment-rows-v1: periodic-report segment tables reach V9 research.

Fixtures are layout-text pages (pypdf ``extraction_mode="layout"`` shape); the
300750 margin page reproduces a saved 2026 half-year excerpt. They are not
authenticated full PDFs.
"""

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from tradingagents.dataflows.disclosure_documents import operating_rows
from tradingagents.dataflows.disclosure_documents_v2 import parse_pages
from tradingagents.dataflows.minimum_sources import MinimumEvidenceSources
from tradingagents.execution.models import AnalysisRequest
from tradingagents.execution.native_runner import native_identity
from tradingagents.research.evidence_freeze import (
    CapabilityStatus,
    FreezeInputs,
    FrozenCapability,
    freeze_evidence_draft,
)
from tradingagents.research.native_policy import fact_views
from tradingagents.research.native_record import build_native_record
from tradingagents.research.native_versions import OPERATING_SEGMENT_POLICY
from tradingagents.research.numeric_catalog import build_numeric_catalog, validate_numeric_catalog

COVER = """宁德时代新能源科技股份有限公司 2026年半年度报告全文
证券代码：300750                    证券简称：宁德时代
宁德时代新能源科技股份有限公司
2026年半年度报告"""

# 千元 composition table with an uncovered product classification.
COMPOSITION = """（1）营业收入构成
                                                                                 单位：千元
                              本报告期                              上年同期
                       金额        占营业收入比重          金额        占营业收入比重      同比增减
 营业收入合计        276,916,580     100%          178,886,316     100%          54.80%
 分行业
 电气机械及器材制造业  276,916,580   100.00%   178,886,316   100.00%   54.80%
 分产品
 动力电池系统        192,124,890    69.38%    131,575,600    73.55%    46.02%
 储能电池系统         53,260,967    19.23%     28,400,000    15.88%    87.54%
 分地区
 境内              189,787,392    68.54%    117,672,000    65.78%    61.28%
 境外               87,129,188    31.46%     61,214,316    34.22%    42.35%
"""

# Saved 300750 half-year page: the product table is printed twice and two
# labels wrap below their numeric line.
MARGIN = """                                               宁德时代新能源科技股份有限公司          2026年半年度报告全文
4、占比   10%以上的产品或服务情况
适用 □不适用
                                                                                 单位：千元
     项目          营业收入          营业成本        毛利率      营业收入比上       营业成本比上       毛利率比上年
                                                     年同期增减        年同期增减         同期增减
 分产品或服务
 动力电池系统           192,124,890  152,492,111   20.63%       46.02%       49.38%       -1.78%
 储能电池系统            53,260,967   40,500,853   23.96%       87.54%       91.46%       -1.56%
 电池材料及回            18,811,078   13,723,882   27.04%       67.23%       54.89%       5.81%
 收、矿产资源
报告期内，公司销售境外的主要产品为电池系统，较上年同期未发生明显变化。公司境外收入                            87,129,188千元，占本期营
（2）占公司营业收入         10%以上的行业、产品或地区情况
适用 □不适用
                                                                                 单位：千元
    项目         营业收入         营业成本          毛利率       营业收入比上       营业成本比上       毛利率比上年
                                                     年同期增减        年同期增减         同期增减
 分业务
 电气机械及器         276,916,580  210,654,890     23.93%       54.80%       57.06%       -1.09%
 材制造业
 分产品
 动力电池系统         192,124,890  152,492,111     20.63%       46.02%       49.38%       -1.78%
 储能电池系统          53,260,967   40,500,853     23.96%       87.54%       91.46%       -1.56%
 电池材料及回          18,811,078   13,723,882     27.04%       67.23%       54.89%       5.81%
 收、矿产资源
 分地区
 境内             189,787,392  149,636,530     21.16%       61.28%       65.01%       -1.78%
 境外              87,129,188   61,018,360     29.97%       42.35%       40.46%       0.95%
（3）公司主营业务数据统计口径在报告期发生调整的情况下，公司最近                              1 年按报告期末口径调整后的主
□适用 不适用
                                                                                        16
"""

# 元/人民币 annual table: label printed above its numbers, an unrecognized
# sales-mode classification, and no composition total.
ANNUAL = """（2）占公司营业收入或营业利润10%以上的行业、产品、地区、销售模式的情况
                                                        单位：元  币种：人民币
 项目      营业收入      营业成本     毛利率   营业收入比上年同期增减  营业成本比上年同期增减  毛利率比上年同期增减
 分行业
 燃气销售       1,000.00     800.00    20.00%     5.00%     4.00%     0.80%
 分地区
 华东地区
                 600.00     450.00    25.00%     3.00%     2.00%     0.70%
 华南            400.00     350.00    12.50%     1.00%     1.00%     0.00%
 分销售模式
 直销            700.00     560.00    20.00%     1.00%     1.00%     0.00%
"""


def pages(*texts):
    return [{"page": index, "text": text} for index, text in enumerate(texts, 1)]


def by_key(rows, table):
    return {(r["classification"], r["name"]): r for r in rows if r["table"] == table}


def catl_document():
    row = {"Title": "宁德时代2026年半年度报告", "Published": "2026-08-28", "Announcement ID": "1225441586",
           "PDF URL": "finalpage/2026-08-28/1225441586.PDF"}
    return parse_pages(pages(COVER, COMPOSITION, MARGIN), row, ts_code="300750.SZ", cutoff="2026-10-05",
                       issuer_name="宁德时代新能源科技股份有限公司", pdf_sha256="b"*64)


def test_composition_table_scales_units_and_keeps_uncovered_total_gap():
    rows, gaps = operating_rows(pages(COMPOSITION), "2026-06-30")
    composition = by_key(rows, "composition")
    assert composition[("region", "境内")]["revenue"] == "189787392000"
    assert composition[("region", "境内")]["raw_unit"] == "千元"
    assert composition[("industry", "电气机械及器材制造业")]["revenue_share_percent"] == "100.00"
    # Products omit a segment: the gap stays; no residual row is invented.
    assert "operating_classification_total_not_covered:product" in gaps
    assert not any(g.endswith((":industry", ":region")) for g in gaps if g.startswith("operating_classification"))
    assert len([r for r in rows if r["classification"] == "product"]) == 2


def test_margin_table_wrapped_labels_duplicates_and_contribution_within_one_classification():
    rows, gaps = operating_rows(pages(COMPOSITION, MARGIN), "2026-06-30")
    margin = by_key(rows, "profitability")
    assert ("business", "电气机械及器材制造业") in margin
    assert ("product", "电池材料及回收、矿产资源") in margin
    # The product table printed twice is one set of rows.
    assert len([r for r in rows if r["table"] == "profitability" and r["classification"] == "product"]) == 3
    home = margin[("region", "境内")]
    assert home["gross_profit"] == str((Decimal(189787392) - Decimal(149636530)) * 1000)
    assert home["cost"] == "149636530000"
    # Regions cover reported revenue, so their shares are of regional gross profit only.
    shares = [Decimal(margin[("region", name)]["gross_profit_share_percent"]) for name in ("境内", "境外")]
    assert sum(shares) == Decimal(100)
    assert margin[("business", "电气机械及器材制造业")]["gross_profit_share_percent"] == "100.0000"
    # A 10%-threshold product table does not cover revenue: gross profit, no share.
    battery = margin[("product", "动力电池系统")]
    assert "gross_profit" in battery and "gross_profit_share_percent" not in battery
    assert "operating_gross_profit_contribution_unavailable:product" in gaps


def test_label_above_numbers_and_unrecognized_classification_are_not_mixed():
    rows, gaps = operating_rows(pages(ANNUAL), "2025-12-31")
    margin = by_key(rows, "profitability")
    assert set(margin) == {("industry", "燃气销售"), ("region", "华东地区"), ("region", "华南")}
    assert margin[("region", "华东地区")]["revenue"] == "600.00"
    # Without a reported revenue total no classification gets a contribution.
    assert not any("gross_profit_share_percent" in r for r in rows)
    assert {"operating_gross_profit_contribution_unavailable:industry",
            "operating_gross_profit_contribution_unavailable:region"} <= set(gaps)


def test_margin_mismatch_rejects_the_whole_table():
    rows, gaps = operating_rows(pages(ANNUAL.replace("12.50%", "15.00%")), "2025-12-31")
    assert rows == []
    assert "operating_table_unqualified:profitability" in gaps
    assert "operating_table_layout_not_admitted" in gaps


def test_conflicting_duplicate_segment_rejects_the_table():
    text = MARGIN.replace(" 储能电池系统            53,260,967   40,500,853", " 储能电池系统            53,260,968   40,500,853", 1)
    rows, gaps = operating_rows(pages(COMPOSITION, text), "2026-06-30")
    assert not [r for r in rows if r["table"] == "profitability"]
    assert "operating_table_unqualified:profitability" in gaps


def test_parse_pages_returns_segments_separately_from_numeric_rows():
    doc = catl_document()
    assert doc["numeric_rows"] == []
    assert len([r for r in doc["segment_rows"] if r["table"] == "profitability"]) == 6
    assert "operating_gross_profit_contribution_unavailable:product" in doc["segment_gaps"]
    summary = parse_pages(pages(COVER.replace("半年度报告", "半年度报告摘要"), MARGIN),
        {"Title": "宁德时代2026年半年度报告摘要", "Published": "2026-08-28", "Announcement ID": "1225441587",
         "PDF URL": "finalpage/2026-08-28/1225441587.PDF"},
        ts_code="300750.SZ", cutoff="2026-10-05", issuer_name=None, pdf_sha256="c"*64)
    assert summary["segment_rows"] == [] and summary["segment_gaps"] == []


def collect(monkeypatch, policy):
    request = SimpleNamespace(effective_config={}, ticker="300750", operating_segment_policy=policy)
    collector = MinimumEvidenceSources(request, "segments", None, lambda key, operation: operation())
    collector.context = {"report": {"Title": "宁德时代2026年半年度报告", "Published": "2026-08-28",
                                    "Announcement ID": "1225441586"}}
    monkeypatch.setattr(collector, "_document_get", lambda *_: catl_document())
    frozen = FreezeInputs("segments", "300750", datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat())
    collector._documents(frozen, "300750.SZ", {"name": "宁德时代新能源科技股份有限公司"})
    return collector, frozen


def test_saved_policy_controls_segment_admission(monkeypatch):
    _, old = collect(monkeypatch, None)
    assert not any(e["source_name"] == "cninfo.operating_detail" for e in old.evidence)
    assert not any("operating_gross_profit" in g for c in old.capabilities for g in c.degradations)
    _, new = collect(monkeypatch, OPERATING_SEGMENT_POLICY)
    segments = [e for e in new.evidence if e["source_name"] == "cninfo.operating_detail"]
    assert len(segments) == 11 and all(e["source_tier"] == "official" for e in segments)
    capability = next(c for c in new.capabilities if c.capability == "operating_detail")
    assert capability.sources == ("cninfo.operating_detail",)
    assert "operating_gross_profit_contribution_unavailable:product" in capability.degradations
    request = AnalysisRequest(ticker="300750.SZ", analysis_date="2026-10-19", effective_config={},
        research_profile="evidence_v1")
    assert native_identity(request)["operating_segment_policy"] == OPERATING_SEGMENT_POLICY


def test_segment_rows_become_operating_facts_and_numeric_anchors(monkeypatch):
    collector, frozen = collect(monkeypatch, OPERATING_SEGMENT_POLICY)
    collector.evidence(frozen, "security_identity", "tushare.stock_basic", {"ts_code": "300750.SZ", "list_date": "20180611"})
    frozen.capabilities.append(FrozenCapability(capability="security_identity", status=CapabilityStatus.QUALIFIED,
                                                reason="offline fixture"))
    record = build_native_record(freeze_evidence_draft(frozen), collector.context, mode="company_research",
                                 include_valuation=True, include_minimum=True)
    segments = [s for s in record.evidence if s.source_name == "cninfo.operating_detail"]
    assert len(segments) == 11 and all(s.availability == "available" for s in segments)
    assert {s.source_family_id for s in segments} == {"cninfo.disclosure:300750.SZ:2026-06-30"}
    ids = {s.evidence_id for s in segments}
    visible = [f for f in fact_views(record)["operating_quality"] if set(f.evidence_ids) <= ids]
    assert len(visible) == 11
    assert any("代码计算毛利润" in f.statement and "不是净利润贡献" in f.statement for f in visible)
    catalog = build_numeric_catalog(record)
    assert catalog["availability"] == "available"
    validate_numeric_catalog(record, catalog)
    anchors = [a for a in catalog["anchors"] if set(a["input_evidence_ids"]) <= ids]
    profit = [a for a in anchors if a["definition_key"] == "operating.gross_profit"]
    shares = [a for a in anchors if a["definition_key"] == "operating.gross_profit_share_percent"]
    assert len(profit) == 6 and all(a["basis"] == "computed_statistic" for a in profit + shares)
    assert sorted(a["metadata"]["classification"] for a in shares) == ["business", "region", "region"]
    assert all(a["lineage"]["calculation_version"] == OPERATING_SEGMENT_POLICY for a in profit + shares)
    # Slim catalog: prior-period, cost and reported-change cells stay in the payload only.
    assert {a["definition_key"] for a in anchors} == {"operating.revenue", "operating.gross_margin_percent",
        "operating.revenue_share_percent", "operating.gross_profit", "operating.gross_profit_share_percent"}
    assert len(catalog["anchors"]) + len(catalog["metadata"]) == 43


def test_runs_saved_before_the_segment_policy_resume_unchanged(tmp_path):
    from tests.test_insight_context import setup
    from tradingagents.execution.native_runner import validate_native_resume
    observer, journal, _ = setup(tmp_path)
    request = AnalysisRequest("002130.SZ", "2026-10-28")
    saved = {k: v for k, v in native_identity(request).items() if k != "operating_segment_policy"}
    journal.put("identity", saved)
    assert validate_native_resume(observer.store, observer.run_id, request) == saved
