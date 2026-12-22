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
const PERIOD_PAIR = /本期 (-?\d+(?:\.\d+)?)，上年同期间 (-?\d+(?:\.\d+)?) CNY/g;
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
    .replace(PERIOD_PAIR, (_, current: string, prior: string) => `本期 ${formatAmount(current, "CNY")}，上年同期间 ${formatAmount(prior, "CNY")}`)
    .replace(TEXT_AMOUNT, (_, value: string, unit: string) => `= ${formatAmount(value, unit)}`);
}

const PRICE_BASIS: Record<string, string> = { qfq: "前复权", hfq: "后复权" };
const DUPLICATE_CONTEXT = /（([^（）·]+ · \d{4}-\d{2}-\d{2})(?: · [^（）]*)?）/g;

/**
 * Display-only cleanup of saved rendered text. Numeric anchors are rendered by
 * research/numeric_catalog.py `render_numeric_anchor` with their subject and
 * date; a model-written parenthetical repeating that context is dropped, and
 * the `qfq`/`hfq` price-basis codes are labelled. Saved text stays unchanged.
 */
export function readableRendered(text: string): string {
  return text.replace(DUPLICATE_CONTEXT, (match, context: string, offset: number) =>
    text.slice(Math.max(0, offset - 160), offset).includes(context) ? "" : match)
    .replace(/\b(qfq|hfq)\b/g, code => PRICE_BASIS[code]);
}

// Mirrors research/numeric_catalog.py `_BASIS_LABELS`.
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
  check_status: { passed: "通过" },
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
