/**
 * Reader labels for saved source names, locators and limitation codes.
 * Names follow the source families in research/source_families.py and the
 * dataflows adapters; limitation meanings follow their producers
 * (research/native_record.py, research/search_admission.py,
 * execution/capability_gateway.py). Saved values stay unchanged; the raw code
 * remains available in tooltips and the collapsed raw-data detail.
 */
import { reasonLabel } from "./readerGaps";

const SOURCE_NAMES: Record<string, string> = {
  "tencent.sina_adjusted_daily": "腾讯复权日行情", "tencent.qfq": "腾讯前复权日行情", "tushare.adjusted_daily": "Tushare 复权日行情",
  "cninfo.document_excerpt": "巨潮公告正文摘录", "cninfo.announcements": "巨潮公告目录", cninfo: "巨潮公告目录",
  "cninfo.operating_detail": "巨潮定期报告经营明细", "cninfo.numeric_row": "巨潮定期报告数值行", "cninfo.irm": "巨潮互动易",
  "sina.financial_detail": "新浪财务明细", "sina.financial_statements": "新浪合并财务报表",
  "tushare.financial_detail": "Tushare 财务明细", "tushare.financial_statements": "Tushare 合并财务报表",
  "sina.company_overview": "新浪公司概况", "sina.company_profile": "新浪公司资料", "eastmoney.stock_profile": "东方财富公司资料",
  "tushare.stock_basic": "Tushare 证券基础信息", "tencent.valuation_snapshot": "腾讯估值快照", "tushare.valuation_history": "Tushare 历史估值",
  "tencent.peer_valuation": "腾讯同行估值", "eastmoney.peer_candidates": "东方财富同行候选",
  "eastmoney.research_reports": "东方财富研报", "eastmoney.dated_forecast": "东方财富机构预测", "ths.dated_forecast": "同花顺机构预测",
  "ths.eps_forecast": "同花顺 EPS 预测", "ths.northbound_flow": "同花顺北向资金", "sina.capital_flow": "新浪资金流向",
  "eastmoney.capital_flow": "东方财富资金流向", "eastmoney.margin_financing": "东方财富融资融券", "eastmoney.lockup_releases": "东方财富限售解禁",
  "eastmoney.insider_trades": "东方财富高管增减持", "eastmoney.bulk_trades": "东方财富大宗交易", "eastmoney.shareholder_counts": "东方财富股东户数",
  "eastmoney.dragon_tiger": "东方财富龙虎榜", "eastmoney.daily_dragon_tiger": "东方财富龙虎榜",
};
const VENDORS: Record<string, string> = { cninfo: "巨潮资讯", sina: "新浪财经", tencent: "腾讯财经", eastmoney: "东方财富", tushare: "Tushare", ths: "同花顺" };

/** Chinese source name; versioned names (`.v2`) share their family label. */
export function sourceLabel(name: string): string {
  if (name.startsWith("web.")) return `网页 · ${name.slice(4)}`;
  const base = name.replace(/\.v\d+$/, "");
  return SOURCE_NAMES[base] ?? (VENDORS[base.split(".")[0]] ? `${VENDORS[base.split(".")[0]]}资料` : name);
}

/** Drop internal document ids and digests from the saved locator label. */
export function readableLocator(label: string): string {
  return label.split(" · ").filter(part => !/^(文档 \d+|SHA256 [0-9a-f]+)$/.test(part)).join(" · ");
}

/** Saved structured fields are JSON; they move to the collapsed raw detail. */
export function isRawFields(kind: string, text: string): boolean {
  if (kind !== "source_fields") return false;
  try { return typeof JSON.parse(text) === "object"; } catch { return false; }
}

const LIMITATIONS: Record<string, string> = {
  web_residue_removed: "已去除网页导航与图片残留，非逐字原文",
  source_reported_not_independently_verified: "来源自述，未经独立核实",
  source_reported_observation: "来源自述的观察",
  selected_web_excerpt: "网页选段，非全文",
  selected_capability_excerpt: "补充资料选段，非全文",
  capability_supplement: "研究过程中补充取得的资料",
  provider_date_estimate: "发布日期为搜索服务估计",
  publication_day_precision: "发布时间仅精确到日",
  announcement_list_title_not_body_or_implementation_proof: "仅为公告目录标题，不代表正文内容或已实施",
  company_disclosure_not_independent_delivery_verification: "公司自身披露，未经独立核实兑现情况",
  selected_document_content_not_all_disclosures: "仅保存选定内容，不是全部披露",
  source_fields_are_not_full_document_text: "结构化字段，不是文件全文",
  partial_source_coverage: "来源覆盖不完整",
  calculation_not_economic_causality: "代码计算，不证明经济因果",
  source_capability_unqualified: "来源未通过资料资格检查，未采用",
  source_point_in_time_unqualified: "无法确认资料截止日当时可用，未采用",
  source_publication_after_cutoff_or_unqualified: "发布时间晚于资料截止日或无法确认，未采用",
  profile_historical_vintage_unverified: "公司资料非截止日当时版本，未采用",
  valuation_historical_vintage_unverified: "估值非截止日当时版本，未采用",
  source_fields_missing_invalid_or_exceed_public_limit: "字段缺失、无效或超出公开长度，未采用",
  document_metadata_unqualified: "公告元数据未通过核对，未采用",
};

/** Reader limitation chips; internal routing tags are hidden, the raw codes stay in `codes`. */
export function sourceLimitations(codes: string[]): Array<{ text: string; codes: string[] }> {
  const rows: Array<{ text: string; codes: string[] }> = [];
  for (const code of codes) {
    if (/^(native_dimension|web_capability|source_field):/.test(code)) continue;
    const text = LIMITATIONS[code] ?? reasonLabel(code) ?? "其他使用限制";
    const same = rows.find(row => row.text === text);
    if (same) same.codes.push(code); else rows.push({ text, codes: [code] });
  }
  return rows;
}
