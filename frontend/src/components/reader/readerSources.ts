/**
 * Reader labels for saved source names and locators. Names follow the source
 * families in research/source_families.py and the dataflows adapters. Saved
 * values stay unchanged; the raw name remains available in tooltips and the
 * collapsed raw-data detail.
 */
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
