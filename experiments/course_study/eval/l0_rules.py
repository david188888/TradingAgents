"""Deterministic screening for date, numeric, citation and structure signals."""

import argparse
import json
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from tradingagents.agents.schemas._insight import InsightCatalog, InsightReport
from tradingagents.research.numeric_catalog import render_numeric_anchor

from .normalize import REF, evaluation_catalog, normalize_report
from .schemas import (
    SECTION_TITLES,
    CostMetrics,
    DateFlag,
    EvidenceBundle,
    L0ReportResult,
    NormalizedReport,
)

_DATE = re.compile(
    r"(?<!\d)(?P<year>20\d{2}|19\d{2})(?:"
    r"[-年](?P<month>\d{1,2})[-月](?P<day>\d{1,2})(?:日)?(?!\d)"
    # Report or document names: the document cannot exist before its period ends.
    r"|\s*年?\s*(?P<report>半年度报告|年度报告|半年报|年报|中报|[一二三四1-4]季报|第?[一二三四1-4]季度报告|Q[1-4]\s*(?:季报|报告|report))"
    # Period mentions: a period containing the cutoff is the current period.
    r"|\s*年?\s*(?P<period>第?[一二三四1-4]季度|上半年|下半年|全年|Q[1-4](?!\d)))",
    re.I,
)
_QUARTERS = {"一": 1, "二": 2, "三": 3, "四": 4, "1": 1, "2": 2, "3": 3, "4": 4}


def _period_span(year: int, label: str) -> tuple[date, date]:
    """First and last day of a named report or period."""
    if label in {"年度报告", "年报", "全年"}:
        return date(year, 1, 1), date(year, 12, 31)
    if label in {"半年度报告", "半年报", "中报", "上半年"}:
        return date(year, 1, 1), date(year, 6, 30)
    if label == "下半年":
        return date(year, 7, 1), date(year, 12, 31)
    quarter = _QUARTERS[re.search(r"[一二三四1-4]", label)[0]]
    ends = ((3, 31), (6, 30), (9, 30), (12, 31))
    return date(year, 3 * quarter - 2, 1), date(year, *ends[quarter - 1])


_NUM = r"[+\-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_VAL = r"(?:P\s*/?\s*[EB]|市盈率|市净率)"
_NUMERIC = re.compile(
    rf"(?<![\d.])(?P<value>{_NUM})\s*(?P<unit>亿元|万元|元\s*/\s*股|%|个百分点|倍|{_VAL}|元(?!\s*/))"
    rf"|(?<![A-Za-z]){_VAL}\s*(?:\([^\n)]{{1,20}}\)\s*)?[:：=约为]?\s*(?P<valuation>{_NUM})(?![\d.%])",
    re.I,
)
_UNITS = {
    "CNY": ("cny", 1),
    "CNY_YI": ("cny", 10**8),
    "元": ("cny", 1),
    "亿元": ("cny", 10**8),
    "万元": ("cny", 10**4),
    "CNY/share": ("share", 1),
    "元/股": ("share", 1),
    "%": ("pct", 1),
    "percent": ("pct", 1),
    "百分点": ("pp", 1),
    "个百分点": ("pp", 1),
    "return_fraction": ("pct", 100),
    "signed_return_fraction": ("pct", 100),
    "ratio": ("pct", 100),
    "multiple": ("multiple", 1),
    "倍": ("multiple", 1),
}
_URL = re.compile(r'https?://[^\s<>\[\]()"，。；、》）]+', re.I)
_ANNOUNCEMENT = re.compile(r"《([^》]*(?:公告|报告|说明|决议|披露)[^》]*)》")


def _date_flags(section: int, text: str, cutoff: date):
    for match in _DATE.finditer(text):
        year = int(match["year"])
        if match["month"]:
            try:
                candidate = date(year, int(match["month"]), int(match["day"]))
            except ValueError:
                continue  # malformed date is not evidence of a future date
            kind = "absolute_date"
        elif match["report"]:
            # A report is flagged when its period ends after the cutoff: it cannot exist yet.
            candidate = _period_span(year, match["report"].upper())[1]
            kind = "report_period"
        else:
            # A period is flagged only when it starts after the cutoff.
            begin, candidate = _period_span(year, match["period"].upper())
            if begin <= cutoff:
                continue
            kind = "period"
        if candidate > cutoff:
            yield DateFlag(section=section, text=match[0], kind=kind, date_or_period_end=candidate)


def _numbers(text: str):
    for match in _NUMERIC.finditer(unicodedata.normalize("NFKC", text)):
        unit = re.sub(r"\s+", "", match["unit"] or "")
        kind, scale = _UNITS.get(unit, ("multiple", 1))
        value = Decimal((match["value"] or match["valuation"]).replace(",", "").replace("−", "-"))
        yield match[0], kind, value * scale


def _urls(text: str):
    return (match[0].rstrip(".,;:!?") for match in _URL.finditer(text))


def _cc_citations(text: str):
    return [*_urls(text), *_ANNOUNCEMENT.findall(text)]


def evaluate_l0(
    report: NormalizedReport,
    evidence: EvidenceBundle,
    *,
    cost_metrics: CostMetrics | None = None,
) -> L0ReportResult:
    values = defaultdict(set)
    displayed_values = defaultdict(set)
    valid_refs = set()
    if merged := evidence.merged:
        valid_refs.update(item.ref for item in (*merged.evidence, *merged.numbers))
        for item in merged.numbers:
            if item.anchor.unit in _UNITS:
                kind, scale = _UNITS[item.anchor.unit]
                values[kind].add(Decimal(item.anchor.value) * scale)
                for _, display_kind, display in _numbers(
                    render_numeric_anchor(item.anchor.model_dump(mode="json"))
                ):
                    if display_kind == kind:
                        displayed_values[kind].add(display)
        for card in merged.evidence:
            for _, kind, value in _numbers(_URL.sub("", card.text)):
                values[kind].add(value)
    if evidence.cc_evidence:
        for _, kind, value in _numbers(_URL.sub("", evidence.cc_evidence)):
            values[kind].add(value)
    for block in re.split(r"\n\s*\n", evidence.cc_evidence or ""):
        # A bare link or title is not archived evidence; require saved surrounding text.
        prose = _URL.sub("", _ANNOUNCEMENT.sub("", block))
        if re.search(
            r"[A-Za-z0-9\u4e00-\u9fff]",
            re.sub(r"^\s*[-#*\s]*(?:URL|链接|来源)\s*[:：]", "", prose, flags=re.M | re.I),
        ):
            valid_refs.update(_cc_citations(block))

    flags, unmatched, citations = [], [], []
    mentions = 0
    for section, body in enumerate(report.sections, 1):
        citations.extend(REF.findall(body))
        # CC has no native alias table. For reports with both evidence types, include both citation styles.
        if evidence.cc_evidence is not None or evidence.merged is None:
            citations.extend(_cc_citations(body))
        prose = _URL.sub("", body)
        flags.extend(_date_flags(section, prose, report.cutoff_date))
        for raw, family, value in _numbers(prose):
            mentions += 1
            if value not in displayed_values[family] and not any(
                abs(value - ref) <= abs(ref) * Decimal("0.01") for ref in values[family]
            ):
                unmatched.append(raw)
    invalid = [ref for ref in citations if ref not in valid_refs]
    return L0ReportResult(
        anon_id=report.anon_id,
        ticker=report.ticker,
        cutoff_date=report.cutoff_date,
        future_leakage_count=len(flags),
        flagged_dates=tuple(flags),
        numeric_mentions=mentions,
        numeric_matched=mentions - len(unmatched),
        numeric_traceability_rate=(mentions - len(unmatched)) / mentions if mentions else None,
        unmatched_numbers=tuple(unmatched),
        total_citations=len(citations),
        invalid_citations=tuple(invalid),
        citation_validity_rate=(len(citations) - len(invalid)) / len(citations)
        if citations
        else None,
        sections_present={
            title: bool(text.strip())
            for title, text in zip(SECTION_TITLES, report.sections, strict=True)
        },
        cost_metrics=cost_metrics or CostMetrics(),
    )


def read_cost_metrics(run_id: str, usage: dict, run_meta: dict) -> CostMetrics:
    for item in (usage, run_meta):
        if item and item["run_id"] != run_id:
            raise ValueError("Telemetry run_id does not match the source report")
    subtotal = usage.get("standard_price_reference", {})
    created, completed = run_meta.get("created_at"), run_meta.get("completed_at")
    elapsed = run_meta.get("wall_clock_sec")
    if elapsed is None and created and completed:
        elapsed = (
            datetime.fromisoformat(completed.replace("Z", "+00:00"))
            - datetime.fromisoformat(created.replace("Z", "+00:00"))
        ).total_seconds()
    return CostMetrics(
        upstream_cost_cny=usage.get("upstream_cost_cny"),
        downstream_cost_cny=usage.get("downstream_cost_cny"),
        total_cost_cny=usage.get("total_cost_cny"),
        wall_clock_sec=elapsed,
        jev_bypass_rate=usage.get("jev_bypass_rate"),
        cache_hit_rate=usage.get("cache_hit_rate", {}).get("share"),
        known_model_cost_subtotal_cny=subtotal.get("known_subtotal"),
        priced_model_attempts=subtotal.get("priced_attempts"),
        dispatched_model_attempts=usage.get("dispatched_insight_attempts"),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-type", choices=("tradingagents", "claude_code"), required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--anon-id", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--usage", type=Path, help="Saved summarize_v9_usage output (native report only)"
    )
    parser.add_argument("--run-meta", type=Path, help="Saved run.json (native report only)")
    parser.add_argument("--merged", type=Path, help="Merged official numeric/evidence catalog JSON")
    parser.add_argument("--cc-evidence", type=Path)
    parser.add_argument("--company-name")
    parser.add_argument("--ticker")
    parser.add_argument("--cutoff-date", type=date.fromisoformat)
    args = parser.parse_args()
    original = args.report.read_text(encoding="utf-8")
    metrics = None
    if args.source_type == "tradingagents":
        native = InsightReport.model_validate_json(original)
        if args.merged or args.cc_evidence:
            parser.error("Native report must use its own saved review catalog")
        report = normalize_report(
            "tradingagents", native, anon_id=args.anon_id, company_name=args.company_name
        )
        evidence = EvidenceBundle(merged=evaluation_catalog(native))
        metrics = read_cost_metrics(
            native.run_id,
            json.loads(args.usage.read_text()) if args.usage else {},
            json.loads(args.run_meta.read_text()) if args.run_meta else {},
        )
    else:
        if args.usage or args.run_meta or not args.cc_evidence or not args.merged:
            parser.error(
                "Claude Code requires --merged and --cc-evidence; native telemetry is unsupported"
            )
        report = normalize_report(
            "claude_code",
            original,
            anon_id=args.anon_id,
            company_name=args.company_name,
            ticker=args.ticker,
            cutoff_date=args.cutoff_date,
        )
        evidence = EvidenceBundle(
            merged=InsightCatalog.model_validate_json(args.merged.read_text()),
            cc_evidence=args.cc_evidence.read_text(),
        )
    result = evaluate_l0(report, evidence, cost_metrics=metrics)
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / f"{report.anon_id}.md").open("x", encoding="utf-8") as out:
        out.write(report.markdown())
    with (args.out / f"{report.anon_id}.l0.json").open("x", encoding="utf-8") as out:
        out.write(result.model_dump_json(indent=2) + "\n")


if __name__ == "__main__":
    main()
