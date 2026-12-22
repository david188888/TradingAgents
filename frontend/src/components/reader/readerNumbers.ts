import type { NumericAnchorV1DTO } from "../../api/contracts";
import { SEGMENT_CLASSES } from "./readerGaps";
import { cleanWebExcerpt } from "./webExcerpt";

/** Display-only formatting; saved values and fact statements stay unchanged. */
export function formatAmount(value: string, unit: string): string {
  const number = Number(value);
  if (!value.trim() || !Number.isFinite(number)) return `${value} ${unit}`.trim();
  const abs = Math.abs(number);
  if (unit === "CNY") {
    if (abs >= 1e8) return `${(number / 1e8).toFixed(2)} 亿元`;
    if (abs >= 1e4) return `${(number / 1e4).toFixed(2)} 万元`;
    return `${number.toFixed(2)} 元`;
  }
  if (unit === "CNY_YI") return `${number.toFixed(2)} 亿元`;
  if (unit === "CNY/share") return `${number.toFixed(abs < 1 ? 4 : 2)} 元/股`;
  if (unit === "return_fraction" || unit === "signed_return_fraction" || unit === "ratio") return `${(number * 100).toFixed(2)}%`;
  if (unit === "%" || unit === "percent") return `${number.toFixed(2)}%`;
  if (unit === "multiple" || unit === "倍") return `${number.toFixed(2)} 倍`;
  return `${value} ${unit}`;
}

const TEXT_AMOUNT = /= (-?\d+(?:\.\d+)?) (CNY\/share|CNY_YI|CNY|signed_return_fraction|return_fraction|ratio|multiple)(?=[。；，,\s]|$)/g;
const FIELD_CODE = /（[a-z_]+\.[a-z0-9_]+）/g;
// research/minimum_evidence.py `fact_statement` writes `未披露` for a blank PDF cell.
const PERIOD_PAIR = /本期 (-?\d+(?:\.\d+)?|未披露)，上年同期间 (-?\d+(?:\.\d+)?|未披露) CNY/g;
const periodAmount = (value: string) => value === "未披露" ? value : formatAmount(value, "CNY");
// `公司披露 <period>（<freq>）<raw PDF label>：本期 …` from research/native_record.py official-row facts.
const OFFICIAL_ROW = /^(公司披露 \S+?（[^（）]+）)(.+?)：本期 /;
const BARE_FIELD = /\b(?:income|balancesheet|cashflow)\.[a-z0-9_]+\b/g;

// Field keys in research/native_record.py operating-detail fact statements.
const SEGMENT_FIELDS: Record<string, [string, string]> = {
  revenue: ["营业收入", "CNY"], prior_revenue: ["上年同期营业收入", "CNY"], cost: ["营业成本", "CNY"],
  gross_margin_percent: ["毛利率", "%"], revenue_share_percent: ["收入占比", "%"],
};

/** Label classification and field keys of a saved segment fact and format its amounts. */
function readableSegment(text: string): string {
  return text.replace(/\b([a-z]+) 分类“/g, (code, key: string) => SEGMENT_CLASSES[key] ? `${SEGMENT_CLASSES[key]}“` : code)
    .replace(/\b([a-z_]+)=(-?\d+(?:\.\d+)?)/g, (code, key: string, value: string) =>
      SEGMENT_FIELDS[key] ? `${SEGMENT_FIELDS[key][0]} ${formatAmount(value, SEGMENT_FIELDS[key][1])}` : code)
    .replace(/(毛利润（营业收入−营业成本）)(-?\d+(?:\.\d+)?) CNY/, (_, head: string, value: string) => head + formatAmount(value, "CNY"))
    .replace(/占同一([a-z]+)分类毛利润合计 (-?\d+(?:\.\d+)?)%/, (code, key: string, value: string) =>
      SEGMENT_CLASSES[key] ? `占${SEGMENT_CLASSES[key]}毛利润合计 ${formatAmount(value, "%")}` : code)
    .replace("；金额 CNY，百分比字段单位 %", "");
}

/** Clean web page residue, hide `（table.field）` codes, label bare codes, and format saved CNY amounts and segment rows. */
export function readableFact(text: string, labels: Record<string, string> = {}): string {
  if (text.startsWith("公司经营披露：")) return readableSegment(text);
  return (text.startsWith("来源《") ? cleanWebExcerpt(text) : text).replace(FIELD_CODE, "").replace(BARE_FIELD, code => labels[code] ?? code)
    .replace(OFFICIAL_ROW, (_, head: string, label: string) => `${head}${cleanRowLabel(label)}：本期 `)
    .replace(PERIOD_PAIR, (_, current: string, prior: string) => `本期 ${periodAmount(current)}，上年同期 ${periodAmount(prior)}`)
    .replace(TEXT_AMOUNT, (_, value: string, unit: string) => `= ${formatAmount(value, unit)}`);
}

// Short labels for official PDF rows, keyed by the field in dataflows/disclosure_documents_v2.py.
// Raw PDF labels are cut at 180 characters or at a line break and keep fill-in notes.
const OFFICIAL_FIELDS: Record<string, string> = {
  revenue: "营业收入", parent_net_income: "归母净利润", consolidated_net_income: "合并净利润", cfo: "经营现金流净额",
  net_income: "净利润", asset_impairment: "资产减值准备", credit_impairment: "信用减值损失", depreciation: "固定资产折旧",
  right_of_use_amortization: "使用权资产摊销", intangible_amortization: "无形资产摊销",
  deferred_expense_amortization: "长期待摊费用摊销", asset_disposal_loss: "处置长期资产损失",
  asset_retirement_loss: "固定资产报废损失", fair_value_loss: "公允价值变动损失", finance_cost: "财务费用",
  investment_loss: "投资损失", deferred_tax_asset: "递延所得税资产减少", deferred_tax_liability: "递延所得税负债增加",
  inventory: "存货减少", operating_receivables: "经营性应收项目减少", operating_payables: "经营性应付项目增加", other: "其他",
};
// Raw label prefixes matched by the same parser (BRIDGE_FIELDS and financial_rows).
const RAW_ROW_PREFIXES: Array<[RegExp, string]> = [
  [/^处置固定资产/, "asset_disposal_loss"], [/^固定资产报废损失/, "asset_retirement_loss"], [/^固定资产折旧/, "depreciation"],
  [/^(?:加：)?资产减值准备/, "asset_impairment"], [/^信用减值损失/, "credit_impairment"], [/^使用权资产摊销/, "right_of_use_amortization"],
  [/^无形资产摊销/, "intangible_amortization"], [/^长期待摊费用摊销/, "deferred_expense_amortization"],
  [/^公允价值变动损失/, "fair_value_loss"], [/^财务费用/, "finance_cost"], [/^投资损失/, "investment_loss"],
  [/^递延所得税资产减少/, "deferred_tax_asset"], [/^递延所得税负债增加/, "deferred_tax_liability"], [/^存货的减少/, "inventory"],
  [/^经营性应收项目的减少/, "operating_receivables"], [/^经营性应付项目的增加/, "operating_payables"],
  [/^经营活动产生的现金流量净额/, "cfo"], [/^(?:1\.)?归属于(?:上市公司|母公司)股东的净利润/, "parent_net_income"],
  [/^[一二三四五六七八九十]+、净利润/, "consolidated_net_income"],
];

/** A clean label for a raw official PDF row label: known rows get a short name, otherwise fill-in notes are dropped. */
export function cleanRowLabel(label: string): string {
  const known = RAW_ROW_PREFIXES.find(([pattern]) => pattern.test(label));
  if (known) return OFFICIAL_FIELDS[known[1]];
  return label.replace(/（[^）]*号填列?）?$/, "").replace(/（[^）]*$/, "") || label;
}

/** Display label of a numeric anchor; the saved label stays in the anchor and its calculation details. */
export function numericLabel(anchor: Pick<NumericAnchorV1DTO, "definition_key" | "label">): string {
  const match = /^official\.(?:cash_bridge|financial)\.([a-z_]+)\./.exec(anchor.definition_key);
  return match && OFFICIAL_FIELDS[match[1]] ? OFFICIAL_FIELDS[match[1]] : cleanRowLabel(anchor.label);
}

const PRICE_BASIS: Record<string, string> = { qfq: "前复权", hfq: "后复权" };
const DUPLICATE_CONTEXT = /（([^（）·]+ · \d{4}-\d{2}-\d{2})(?: · [^（）]*)?）/g;

/**
 * Display-only cleanup of saved rendered text. Numeric anchors are rendered by
 * research/numeric_catalog.py `render_numeric_anchor` with their subject and
 * date; a model-written parenthetical repeating that context is dropped, and
 * the `qfq`/`hfq` price-basis codes are labelled. Saved text stays unchanged.
 */
export function readableRendered(text: string, compact: (text: string) => string = value => value): string {
  return compact(text.replace(DUPLICATE_CONTEXT, (match, context: string, offset: number) =>
    text.slice(Math.max(0, offset - 160), offset).includes(context) ? "" : match))
    .replace(/\b(qfq|hfq)\b/g, code => PRICE_BASIS[code]);
}

// Unit text and fixed digits of `render_numeric_anchor`; `null` digits print the saved value as is.
function renderedUnit(unit: string): [string, number, number | null] {
  if (unit === "CNY") return ["亿元", 1e-8, 2];
  if (unit === "CNY_YI") return ["亿元", 1, 2];
  if (unit === "CNY/share") return ["元/股", 1, 4];
  if (unit === "return_fraction" || unit === "signed_return_fraction" || unit === "ratio") return ["%", 100, 2];
  if (unit === "%" || unit === "percent") return ["%", 1, 2];
  if (unit === "multiple" || unit === "倍") return ["倍", 1, 2];
  if (unit === "dimensionless") return ["（无量纲）", 1, 2];
  return [unit, 1, null];
}

/** The context and label text `render_numeric_anchor` writes before the number. */
function renderedAnchorPrefix(anchor: NumericAnchorV1DTO): string {
  const meta = anchor.metadata;
  const parts = [anchor.subject];
  if ("report_period" in meta) parts.push(meta.report_period + ("frequency" in meta ? `（${meta.frequency}）` : "报告期"));
  if ("prior_period" in meta) parts.push(`对比上年同期 ${meta.prior_period}`);
  if ("observation_role" in meta) parts.push(meta.observation_role === "current" ? "本期" : "上年同期");
  if ("forecast_year" in meta) parts.push(`${meta.forecast_year}年预测`);
  if ("published" in meta) parts.push(`报告发布 ${meta.published}`);
  if ("as_of" in meta) parts.push(String(meta.as_of));
  if ("quote_timestamp" in meta) parts.push(`报价时间 ${meta.quote_timestamp}`);
  if (meta.quote_basis === "unsettled_session_snapshot") parts.push("尚未结算快照，非收盘价");
  if ("window_start" in meta && "window_end" in meta) parts.push(`历史窗口 ${meta.window_start} 至 ${meta.window_end}`);
  if ("sample_size" in meta) parts.push(`样本 ${meta.sample_size}`);
  if ("tail_sample_size" in meta) parts.push(`尾部样本 ${meta.tail_sample_size}`);
  for (const [key, label] of [["price_basis", "价格口径"], ["adjustment_anchor", "复权锚点"], ["source_basis", "口径"]]) {
    if (key in meta) parts.push(`${label} ${meta[key]}`);
  }
  if ("check_status" in meta) parts.push(`检查状态 ${meta.check_status}`);
  return `${parts.join(" · ")} · ${anchor.label} `;
}

const escapeRegExp = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * Display-only: replace each inline numeric binding written by `render_numeric_anchor`
 * ("subject · period · basis · label value（basis）") with a compact "value unit" and the
 * caller's marker. The prose already names the metric, so the label, period and basis move
 * to the marker's title and the evidence drawer. Only fragments that match a given anchor
 * exactly, value included, change.
 */
export function compactAnchors(text: string, anchors: NumericAnchorV1DTO[], marker: (anchor: NumericAnchorV1DTO) => string = () => ""): string {
  let result = text;
  for (const anchor of anchors) {
    const prefix = renderedAnchorPrefix(anchor);
    if (!result.includes(prefix)) continue;
    const [unit, scale, digits] = renderedUnit(anchor.unit);
    const pattern = new RegExp(`${escapeRegExp(prefix)}(-?\\d+(?:\\.\\d+)?(?:[eE][+-]?\\d+)?)${escapeRegExp(unit)}（${escapeRegExp(BASIS[anchor.basis])}）`, "g");
    const expected = Number(anchor.value) * scale;
    result = result.replace(pattern, (match, number: string) => {
      const same = digits === null ? number === anchor.value : Math.abs(Number(number) - expected) <= 0.5 * 10 ** -digits + 1e-9;
      return same ? `${number}${unit === "%" ? "" : " "}${unit}${marker(anchor)}` : match;
    });
  }
  return result;
}

// Mirrors research/numeric_catalog.py `_BASIS_LABELS`; also the rendered basis text.
export const BASIS: Record<NumericAnchorV1DTO["basis"], string> = {
  actual_reported: "实际披露", observed_quote: "行情观察", institution_forecast: "机构预测，非已实现",
  computed_statistic: "代码计算", accounting_check: "会计核查，不证明经济因果", valuation_reference: "假设参考，非内在价值",
};

const META_LABELS: Record<string, string> = {
  report_period: "报告期", frequency: "期间", prior_period: "对比期", forecast_year: "预测年度", institution: "机构",
  published: "报告发布", as_of: "截至", quote_timestamp: "报价时间", window_label: "窗口", sample_size: "样本数",
  tail_sample_size: "尾部样本数", price_basis: "价格口径", adjustment_anchor: "复权锚点", source_basis: "口径",
  check_status: "检查状态", page: "页码",
};
const META_VALUES: Record<string, Record<string, string>> = {
  price_basis: PRICE_BASIS,
  observation_role: { current: "本期", previous: "上年同期" },
  // `check_status` values: agents/schemas/_evidence_checks.py check `status`.
  check_status: { passed: "通过", conflict: "存在冲突", unavailable: "无法核对" },
  quote_basis: { unsettled_session_snapshot: "尚未结算快照，非收盘价" },
};

/** Human-readable metadata; keys without a label stay in the collapsed calculation details. */
export function readableMetadata(metadata: NumericAnchorV1DTO["metadata"]): string[] {
  const parts: string[] = [];
  for (const [key, raw] of Object.entries(metadata)) {
    const value = String(raw);
    if (key === "observation_role" || key === "quote_basis") {
      if (META_VALUES[key][value]) parts.push(META_VALUES[key][value]);
    } else if (key === "window_start" && "window_end" in metadata) {
      parts.push(`历史窗口 ${value} 至 ${metadata.window_end}`);
    } else if (META_LABELS[key]) {
      parts.push(`${META_LABELS[key]} ${META_VALUES[key]?.[value] ?? value}`);
    }
  }
  return parts;
}
