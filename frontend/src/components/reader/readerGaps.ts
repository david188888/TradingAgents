/**
 * Reader labels for saved `record.gaps` codes. Meanings follow their producers:
 * collector coverage (research/native_record.py, dataflows/minimum_sources.py,
 * dataflows/disclosure_documents_v2.py), search admission
 * (research/search_admission.py, research/search_recovery.py), the capability
 * gateway (execution/capability_gateway.py) and the Insight graph
 * (graph/insight_research.py). Unknown codes keep a generic label; the raw
 * code is always available in `codes`.
 */
export type GapGroup = "conclusion" | "data" | "technical";
export interface GapRow { group: GapGroup; text: string; codes: string[]; urls: string[] }

export const GAP_GROUPS: Array<[GapGroup, string]> = [["conclusion", "影响结论"], ["data", "资料不全"], ["technical", "技术细节"]];

const CAPABILITIES: Record<string, string> = {
  security_identity: "证券身份", price_history: "历史行情", fundamentals: "财务报表", event_coverage: "公告目录",
  announcement_bodies: "公告正文", operating_detail: "官方经营与财务明细", dated_forecasts: "机构预测",
  company_profile: "公司简介", valuation: "估值", peer_context: "同行对比",
};
// Usable statuses (CapabilityStatus.is_usable, plus "available") are not limitations.
const COVERAGE: Record<string, string | null> = {
  qualified: null, available: null, covered_no_matching: null, not_applicable: null,
  partial: "部分可用", unavailable: "未获取", coverage_unknown: "覆盖范围未知",
};
const REASONS: Record<string, string> = {
  document_selected_excerpts_only: "公告正文只保存了选定页摘录，不是全文",
  official_numeric_layout_not_admitted: "官方 PDF 中的数值表未能可靠解析，未采用其中数值",
  cash_bridge_complete_table_not_admitted: "现金流量补充资料未完整解析，未采用",
  cash_bridge_explicit_header_missing: "现金流量补充资料缺少明确表头，相关行未采用",
  cash_bridge_nonadjacent_header: "现金流量补充资料的表头与数据不相邻，未采用",
  sampled_institution_forecasts_not_complete_consensus: "机构预测为选取样本，不是完整一致预期",
  industry_candidates_not_business_equivalence: "同行为行业候选样本，不代表业务可比",
  selected_peers_not_full_industry_population: "同行样本不是全行业",
  valuation_history_unavailable: "未取得历史估值序列",
  valuation_snapshot_unavailable: "未取得估值快照",
  peer_quotes_unavailable: "未取得同行报价",
  profile_budget_exhausted: "公司简介采集预算已用尽",
  forecast_budget_exhausted: "机构预测采集预算已用尽",
  valuation_budget_exhausted: "估值采集预算已用尽",
  operating_table_layout_not_admitted: "定期报告中的分业务收入与毛利表未能可靠解析，未采用",
};
const PROFILE_FIELDS: Record<string, string> = { introduction: "公司介绍", main_business: "主营业务", business_scope: "经营范围", industry: "所属行业" };
const VENDORS: Record<string, string> = { eastmoney: "东方财富", ths: "同花顺" };
const FIELDS: Record<string, string> = { revenue: "营业收入" };
export const SEGMENT_CLASSES: Record<string, string> = { industry: "分行业", product: "分产品", region: "分地区", business: "分业务", segment: "分部" };
const SEGMENT_TABLES: Record<string, string> = { composition: "营业收入构成表", profitability: "收入、成本与毛利率表" };
const URL_REJECTIONS: Record<string, string> = {
  original_body_missing: "个联网结果未取得原文正文，未采用",
  publication_unverified_or_after_cutoff: "个联网结果发布时间无法确认或晚于资料截止日，未采用",
  historical_vintage_unverified: "个联网结果无法确认截止日当时的版本，未采用",
  search_task_scope_missing: "个联网结果无法对应到检索任务，未采用",
  source_contract_unqualified: "个联网结果不符合资料格式要求，未采用",
};

export function reasonLabel(reason: string): string | null {
  const [head, value = ""] = reason.split(/:(.*)/s);
  if (REASONS[reason]) return REASONS[reason];
  if (head === "profile_field_missing") return `缺少${PROFILE_FIELDS[value] ?? "部分字段"}`;
  if (head === "forecast_source_no_admitted_rows") return `${VENDORS[value] ?? "部分来源"}没有合格的预测记录`;
  if (head === "official_financial_cells_ambiguous") return `官方报表中${FIELDS[value] ?? "部分科目"}的单元格边界不清，未采用`;
  if (head === "operating_gross_profit_contribution_unavailable") return `${SEGMENT_CLASSES[value] ?? "部分分类"}数据未覆盖全部营业收入，未计算毛利润贡献占比`;
  if (head === "operating_classification_total_not_covered") return `${SEGMENT_CLASSES[value] ?? "部分分类"}收入合计与营业收入不一致，可能未列全部业务`;
  if (head === "operating_table_unqualified") return `${SEGMENT_TABLES[value] ?? "分业务表"}未通过核对，未采用其中数值`;
  return null;
}

function workflowRow(code: string, roles: Record<string, string>): Omit<GapRow, "codes" | "urls"> {
  const [head, value = ""] = code.split(/:(.*)/s);
  const conclusion = (text: string) => ({ group: "conclusion" as const, text });
  const data = (text: string) => ({ group: "data" as const, text });
  const technical = (text: string) => ({ group: "technical" as const, text });
  if (code === "unreviewed_insights") return conclusion("部分观点尚未完成审阅。");
  if (code === "synthesis_unavailable") return conclusion("综合判断未通过生成或引用核验，合格专项观点仍保留。");
  if (code === "focus_unavailable") return conclusion("关注问题尚未形成有效回应，基础研究保留。");
  for (const [role, label] of Object.entries(roles)) {
    if (code === `${role}_partial`) return conclusion(`${label}部分输出未形成可采纳观点。`);
    if (code === `response_${role}_unresolved`) return conclusion(`${label}仍有未解决的质疑。`);
  }
  if (head === "field_conflict") return data("联网资料对同一字段给出了不一致的数值。");
  if (code === "search_no_qualified_delta") return data("一轮联网补搜没有带来合格的新资料。");
  if (code === "capability_no_qualified_delta") return data("一轮结构化数据补充没有带来合格的新资料。");
  if (head === "capability_empty") return data("一项结构化数据补充没有返回资料。");
  if (head === "capability_unavailable") return data("一项结构化数据补充调用失败。");
  if (code === "search_budget_or_time_exhausted") return technical("联网补搜的预算或时间已用尽，部分问题未检索。");
  if (head === "capability_role_limit") return technical(`${roles[value] ?? "一个专项"}的结构化数据补充请求超过每个专项的次数上限，其余请求未执行。`);
  if (code === "capability_budget_exhausted") return technical("结构化数据补充预算已用尽，其余请求未执行。");
  if (head === "capability_use_search_path") return technical("新闻类请求需走联网搜索，未作为结构化数据补充执行。");
  if (code === "capability_request_truncated") return technical("单次结构化数据补充请求过多，超出部分未执行。");
  if (code === "capability_request_invalid") return technical("部分结构化数据补充请求格式无效，未执行。");
  if (head === "capability_not_visible") return technical("请求的数据能力对该专项不可用，未执行。");
  if (head === "capability_query_required") return technical("公告检索请求缺少有效关键词，未执行。");
  if (head === "capability_card_limit") return technical("一项数据能力本次运行的调用次数已达上限。");
  if (head === "search_gap" || code.startsWith("search_")) return data("定向补搜未完全补齐资料，请核查观点局限。");
  return technical("其他资料或流程限制。");
}

/** Group saved gaps for reading: usable coverage is dropped, per-URL rejections are counted. */
export function readerGaps(gaps: string[], roles: Record<string, string>): GapRow[] {
  const rows: GapRow[] = [];
  const capabilities = new Map<string, { status: string | null; reasons: string[]; codes: string[] }>();
  const urls = new Map<string, string[]>();
  const add = (row: Omit<GapRow, "codes" | "urls">, code: string) => {
    const same = rows.find(item => item.group === row.group && item.text === row.text);
    if (same) same.codes.push(code); else rows.push({ ...row, codes: [code], urls: [] });
  };
  for (const code of gaps) {
    const [head, rest = ""] = code.split(/:(.*)/s);
    if (head === "global_coverage" || head === "global_gap") {
      const [capability, detail = ""] = rest.split(/:(.*)/s);
      const entry = capabilities.get(capability) ?? { status: null, reasons: [], codes: [] };
      if (head === "global_coverage") entry.status = detail; else entry.reasons.push(detail);
      entry.codes.push(code);
      capabilities.set(capability, entry);
    } else if (URL_REJECTIONS[head]) {
      urls.set(head, [...(urls.get(head) ?? []), rest]);
    } else {
      add(workflowRow(code, roles), code);
    }
  }
  for (const [capability, entry] of capabilities) {
    const status = entry.status === null ? null : entry.status in COVERAGE ? COVERAGE[entry.status] : "状态未知";
    if (!status && !entry.reasons.length) continue;
    const reasons = [...new Set(entry.reasons.map(reason => reasonLabel(reason) ?? "其他资料缺口"))];
    const name = CAPABILITIES[capability] ?? "其他资料";
    rows.push({ group: "data", text: `${name}：${[status, reasons.join("；")].filter(Boolean).join("。")}。`, codes: entry.codes, urls: [] });
  }
  for (const [head, values] of urls) {
    rows.push({ group: "technical", text: `${values.length} ${URL_REJECTIONS[head]}。`, codes: [head], urls: values });
  }
  return rows;
}
