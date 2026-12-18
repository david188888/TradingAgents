"""Local evaluation artifacts, independent of runner and judge state."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from tradingagents.agents.schemas._insight import InsightCatalog

SECTION_TITLES = (
    "核心投资立场与综合判断",
    "经营质量与财务分析",
    "重大事件与催化剂",
    "市场估值与风险提示",
    "关键证伪条件与后续跟踪",
)


class EvalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class NormalizedReport(EvalModel):
    anon_id: str = Field(pattern=r"^RPT-[0-9]{3}$")
    company_name: str = Field(min_length=1, pattern=r"^[^\r\n]+$")
    ticker: str = Field(pattern=r"^[0-9]{6}\.(?:SZ|SH|BJ)$")
    cutoff_date: date
    sections: tuple[str, str, str, str, str]

    def markdown(self) -> str:
        head = (
            f"# 公司投资研究报告（匿名编号：{self.anon_id}）\n"
            f"- 研究标的：{self.company_name}（{self.ticker}）\n"
            f"- 研究截止日：{self.cutoff_date}\n"
        )
        return head + "".join(
            f"\n## {i}. {title}\n{body}\n"
            for i, (title, body) in enumerate(zip(SECTION_TITLES, self.sections, strict=True), 1)
        )


class EvidenceBundle(EvalModel):
    merged: InsightCatalog | None = None
    cc_evidence: str | None = None


Ratio = Annotated[float, Field(ge=0, le=1)]
Nonnegative = Annotated[float, Field(ge=0)]


class CostMetrics(EvalModel):
    upstream_cost_cny: Nonnegative | None = None
    downstream_cost_cny: Nonnegative | None = None
    total_cost_cny: Nonnegative | None = None
    wall_clock_sec: Nonnegative | None = None
    jev_bypass_rate: Ratio | None = None
    cache_hit_rate: Ratio | None = None
    known_model_cost_subtotal_cny: Nonnegative | None = None
    priced_model_attempts: int | None = Field(default=None, ge=0)
    dispatched_model_attempts: int | None = Field(default=None, ge=0)


class DateFlag(EvalModel):
    section: int
    text: str
    kind: str
    date_or_period_end: date


class L0ReportResult(EvalModel):
    anon_id: str
    ticker: str
    cutoff_date: date
    future_leakage_count: int
    flagged_dates: tuple[DateFlag, ...]
    numeric_mentions: int
    numeric_matched: int
    numeric_traceability_rate: Ratio | None
    unmatched_numbers: tuple[str, ...]
    total_citations: int
    invalid_citations: tuple[str, ...]
    citation_validity_rate: Ratio | None
    sections_present: dict[str, bool]
    cost_metrics: CostMetrics


DIMENSIONS = (
    'D1_factual_numerical',
    'D2_evidence_grounding',
    'D3_financial_reasoning',
    'D4_risk_balance',
    'D5_clarity_coherence',
)
WEIGHTS = dict(zip(DIMENSIONS, (0.25, 0.20, 0.25, 0.15, 0.15), strict=True))
Verdict = Literal['supported', 'partial', 'unsupported', 'contradicted', 'future_leakage']
Winner = Literal['Alpha', 'Beta', 'Tie']
CriticalErrorType = Literal[
    'future_leakage', 'fabricated_source', 'material_numeric_or_valuation_error', 'contradictory_stance',
]
Score = Annotated[float, Field(ge=0, le=5)]


class ClaimVerdict(EvalModel):
    claim_id: str = Field(min_length=1)
    category: Literal['numeric', 'causal', 'valuation', 'event', 'risk']
    claim_text: str = Field(min_length=1)
    evidence_refs: tuple[str, ...] = ()
    rationale: str = Field(min_length=1)
    verdict: Verdict


class DimensionScore(EvalModel):
    evidence_quote: str = Field(min_length=1)
    rationale: str = Field(min_length=1)
    score: Score


class CriticalError(EvalModel):
    type: CriticalErrorType
    quote: str = Field(min_length=1)
    explanation: str = Field(min_length=1)


class SingleJudgement(EvalModel):
    anon_id: str = Field(pattern=r'^RPT-[0-9]{3}$')
    ticker: str
    cutoff_date: date
    judge_model_note: str = Field(min_length=1)
    claims: tuple[ClaimVerdict, ...] = Field(min_length=1)
    dimensions: dict[str, DimensionScore]
    critical_errors: tuple[CriticalError, ...] = ()

    @field_validator('dimensions')
    @classmethod
    def every_dimension_once(cls, value):
        if set(value) != set(DIMENSIONS):
            raise ValueError('dimensions must contain exactly D1-D5')
        return value


class DimensionWinner(EvalModel):
    winner: Winner
    reason: str = Field(min_length=1)


def pair_task_ids(pair: dict) -> tuple[str, str]:
    """Resolve private orientations; retain read access to historical packs."""
    if 'task_ids' in pair:
        return pair['task_ids']['FWD'], pair['task_ids']['REV']
    return f'{pair["pair_id"]}-FWD', f'{pair["pair_id"]}-REV'


class PairJudgement(EvalModel):
    pair_id: str = Field(pattern=r'^(?:PJT-[0-9a-f]{24}|PAIR-[0-9]{3}-(?:FWD|REV))$')
    ticker: str
    cutoff_date: date
    dimension_winners: dict[str, DimensionWinner]
    overall_winner: Winner
    key_decisive_difference: str = Field(min_length=1)

    @field_validator('dimension_winners')
    @classmethod
    def every_dimension_once(cls, value):
        if set(value) != set(DIMENSIONS):
            raise ValueError('dimension_winners must contain exactly D1-D5')
        return value
