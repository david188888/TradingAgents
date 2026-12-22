import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { InsightReportDTO } from "../../api/contracts";
import { InsightReader } from "./InsightReader";
import { NativeResearchPage } from "./NativeResearchPage";
import { cleanRowLabel, compactAnchors, formatAmount, numericLabel, readableFact, readableRendered } from "./readerNumbers";
import { sourceLabel } from "./readerSources";

vi.mock("../../hooks/useReportExplanation", () => ({ useReportExplanation: () => ({response: null, error: false}) }));
vi.mock("../../hooks/useFieldLabels", () => ({ useFieldLabels: () => ({ "income.revenue": "营业收入" }) }));

vi.mock("../../hooks/useReaderProcess", () => ({
  useReaderProcess: () => ({ response: null, error: false, retry: vi.fn() }),
  useReaderAgent: () => ({ response: null, error: false, retry: vi.fn() }),
}));

const report: InsightReportDTO = {
  schema_version: "insight-research-v1", construction: "native", run_id: "run-a", ticker: "002130.SZ",
  mode: "company_research", analysis_date: "2026-10-28", gaps: ["unreviewed_insights"], stages: {},
  catalogs: { operating_quality: { snapshot_id: "snapshot-a", evidence: [], numbers: [], sources: [{
    evidence_id: "source-a", source_name: "已保存公告", source_kind: "official", source_family_id: null,
    availability: "available", public_url: "https://example.com/report", published_at: null,
    usable_as_of: "2026-10-01T00:00:00Z", captured_at: null, limitations: [],
    content: { kind: "excerpt", text: "原始披露支持片段", locator_label: "第十页", content_sha256: "a".repeat(64), truncated: false },
  }] } },
  insights: [{ insight_id: "insight-a", role: "operating_quality", index: 0, revision: 1, snapshot_id: "snapshot-a", catalog_id: "operating_quality",
    status: "accepted", proposal: { claim: "客户结构仍需核查", reasoning: "需要后续披露", limitations: "资料不完整", evidence_refs: ["E1"] },
    rendered: { claim: "客户结构仍需核查", reasoning: "需要后续披露", limitations: "资料不完整" },
    fact_ids: ["fact-a"], source_ids: ["source-a"], numeric_ids: [], issues: [] }],
  reviews: [], responses: [], synthesis: null, focus_question: null, focus_insights: [], superseded_ids: [], search_requests: {},
};

const inventory = {
  anchor_id: "num.inventory", definition_key: "financial.balancesheet.inventories", label: "存货", subject: "002130.SZ",
  basis: "actual_reported" as const, value: "1139000000", unit: "CNY", required_fact_ids: ["fact-a"], input_evidence_ids: ["source-a"],
  snapshot_id: "snapshot-a", metadata: {report_period: "2025-09-30", source_basis: "合并报表，期间长度未另行认定"},
  lineage: {kind: "source" as const}, limitations: [],
};
// Text exactly as research/numeric_catalog.py `render_numeric_anchor` writes it.
const inventoryText = "002130.SZ · 2025-09-30报告期 · 口径 合并报表，期间长度未另行认定 · 存货 11.39亿元（实际披露）";
const payables = {
  ...inventory, anchor_id: "num.payables", definition_key: "official.cash_bridge.operating_payables.previous",
  label: "经营性应付项目的增加（减少以“－”号填", basis: "accounting_check" as const, value: "37000000",
  metadata: {frequency: "H1", page: 182, raw_unit: "元", report_period: "2025-06-30", observation_role: "previous"},
};
const payablesText = "002130.SZ · 2025-06-30（H1） · 上年同期 · 经营性应付项目的增加（减少以“－”号填 0.37亿元（会计核查，不证明经济因果）";

describe("inline numeric bindings", () => {
  it("compacts saved anchor fragments and keeps unmatched text", () => {
    // The prose names the metric; inline text keeps only "value unit" and the marker.
    expect(compactAnchors(`存货余额为${inventoryText}逐期上升`, [inventory], () => "[M]")).toBe("存货余额为11.39 亿元[M]逐期上升");
    expect(compactAnchors(`高于上年同期${payablesText}。`, [payables])).toBe("高于上年同期0.37 亿元。");
    // A different value is not this anchor: the saved fragment stays.
    const other = inventoryText.replace("11.39", "12.33");
    expect(compactAnchors(other, [inventory])).toBe(other);
  });
});

describe("numeric labels", () => {
  it("shows clean Chinese labels for cut or annotated official PDF rows", () => {
    expect(numericLabel({definition_key: "official.cash_bridge.operating_payables.current", label: "经营性应付项目的增加（减少以“－”号填"})).toBe("经营性应付项目增加");
    expect(numericLabel({definition_key: "official.cash_bridge.depreciation.previous", label: "固定资产折旧、油气资产折耗、生产性生物资"})).toBe("固定资产折旧");
    expect(numericLabel({definition_key: "official.financial.parent_net_income.current", label: "1.归属于母公司股东的净利润（净亏损"})).toBe("归母净利润");
    expect(numericLabel({definition_key: "financial.balancesheet.inventories", label: "存货"})).toBe("存货");
    expect(cleanRowLabel("投资收益（损失以“－”号填列）")).toBe("投资收益");
    expect(cleanRowLabel("某项目（未闭合说明")).toBe("某项目");
  });
});

describe("Insight Reader", () => {
  it.each(["review", "response"])("exposes saved counterevidence from a %s", (kind) => {
    const record = structuredClone(report);
    const source = {...record.catalogs.operating_quality.sources[0], evidence_id: "counter-source",
      source_name: "反证公告", content: {...record.catalogs.operating_quality.sources[0].content!, text: "反证的原始支持片段"}};
    record.catalogs.operating_quality.sources.push(source);
    record.catalogs.operating_quality.evidence.push({ref: "E2", fact_id: "counter-fact", text: "反证事实摘要", source_ids: [source.evidence_id]});
    const note = {...record.insights[0], insight_id: "review-note", fact_ids: ["counter-fact"], source_ids: [source.evidence_id]};
    if (kind === "review") record.reviews.push({target_id: "insight-a", status: "challenged", concern: "依据存在冲突", reasoning: "核查反证", source_ids: note.source_ids, note});
    else record.responses.push({target_id: "insight-a", action: "maintain", reasoning: "已核查反证", source_ids: note.source_ids, replacement_id: null, note});
    render(<InsightReader record={record}/>);
    fireEvent.click(screen.getByRole("button", {name: kind === "review" ? "查看质疑依据（1 项来源）" : "查看回应依据（1 项来源）"}));
    expect(screen.getByText("反证的原始支持片段")).toBeTruthy();
    expect(screen.getByText("E2：反证事实摘要")).toBeTruthy();
  });

  it("keeps findings and source locations without manufacturing a stance", () => {
    render(<InsightReader record={report}/>);
    expect(screen.getByText("客户结构仍需核查")).toBeTruthy();
    expect(screen.getByText(/暂未形成总体判断/)).toBeTruthy();
    expect(screen.queryByText("原始披露支持片段")).toBeNull();
    fireEvent.click(screen.getByRole("button", {name: "查看保存依据（1 项来源）"}));
    expect(screen.getByRole("dialog", {name: "查看保存依据"})).toBeInTheDocument();
    expect(screen.getByText("原始披露支持片段")).toBeTruthy();
    expect(screen.getByText(/第十页/)).toBeTruthy();
    expect(screen.getByText(/部分观点尚未完成审阅/)).toBeTruthy();
    expect(screen.queryByText("中性")).toBeNull();
  });

  it("renders structured Markdown and collapses only the long synthesis reasoning", () => {
    const record = structuredClone(report);
    record.synthesis = {judgement:"**谨慎看待经营改善**",stance:"neutral",reasoning:`## 核心论证\n\n${"长论证段落。".repeat(220)}`,
      limitations:"**资料口径仍有限**",next_check:"1. 核对后续现金流",insight_ids:["insight-a"],reference_ids:{}};
    const {container} = render(<InsightReader record={record}/>);
    const longform = container.querySelector<HTMLDetailsElement>("[data-longform]")!;
    expect(longform.open).toBe(false);
    expect(screen.getByText("谨慎看待经营改善")).toBeVisible();
    expect(screen.getByText("资料口径仍有限")).toBeVisible();
    expect(screen.getByRole("heading",{name:"核心论证"})).toBeInTheDocument();
    fireEvent.click(screen.getByText("展开完整综合论证"));
    expect(longform.open).toBe(true);
    expect(screen.getByText("核对后续现金流")).toBeVisible();
  });

  it("links synthesis citations to the referenced Insight cards", () => {
    const record = structuredClone(report);
    record.synthesis = {judgement:"判断成立。[I1]",stance:"neutral",reasoning:"论证[I1][I9]",
      limitations:"局限[I1]",next_check:"核查[I1]",insight_ids:["insight-a"],reference_ids:{I1:"insight-a"}};
    render(<InsightReader record={record}/>);
    const links = screen.getAllByRole("link", {name: "[I1]"});
    expect(links).toHaveLength(4);
    for (const link of links) {
      expect(link).toHaveAttribute("href", "#insight-a");
      expect(link).toHaveAttribute("title", "客户结构仍需核查（1 项来源）");
    }
    expect(screen.queryByRole("link", {name: "[I9]"})).toBeNull();
    expect(screen.getByText(/\[I9\]/)).toBeInTheDocument();
  });

  it("states how many unknown synthesis citations were removed", () => {
    const record = structuredClone(report);
    record.synthesis = {judgement:"判断成立。[I1]",stance:"neutral",reasoning:"论证[I1]",limitations:"局限",next_check:"核查",
      insight_ids:["insight-a"],reference_ids:{I1:"insight-a"},dropped_refs:["E3","N2"]};
    render(<InsightReader record={record}/>);
    expect(screen.getByText("综合中有 2 个无效引用编号已移除")).toHaveAttribute("title", "E3、N2");
  });

  it("groups saved limitations, hides qualified coverage and counts per-URL rejections", () => {
    const record = structuredClone(report);
    record.gaps = ["unreviewed_insights", "global_coverage:fundamentals:qualified", "global_coverage:announcement_bodies:partial",
      "global_gap:announcement_bodies:document_selected_excerpts_only", "global_gap:company_profile:profile_field_missing:industry",
      "global_coverage:company_profile:partial", "global_gap:dated_forecasts:forecast_source_no_admitted_rows:ths",
      "capability_role_limit:event_context", "capability_role_limit:event_context",
      "original_body_missing:https://a.example/1", "original_body_missing:https://b.example/2",
      "publication_unverified_or_after_cutoff:https://c.example/3", "brand_new_code:x"];
    const {container} = render(<InsightReader record={record}/>);
    const section = container.querySelector(".ir-gaps")!;
    expect(section).not.toHaveTextContent("财务报表");
    expect(section).not.toHaveTextContent(/qualified|global_|original_body_missing|capability_role_limit/);
    expect(screen.getByRole("heading", {name: "影响结论"})).toBeInTheDocument();
    expect(screen.getByText("部分观点尚未完成审阅。")).toBeInTheDocument();
    expect(screen.getByRole("heading", {name: "资料不全"})).toBeInTheDocument();
    expect(screen.getByText("公告正文：部分可用。公告正文只保存了选定页摘录，不是全文。")).toBeInTheDocument();
    expect(screen.getByText("公司简介：部分可用。缺少所属行业。")).toBeInTheDocument();
    expect(screen.getByText("机构预测：同花顺没有合格的预测记录。")).toBeInTheDocument();
    expect(screen.getByText("技术细节（4）")).toBeInTheDocument();
    expect(screen.getAllByText("事件研究的结构化数据补充请求超过每个专项的次数上限，其余请求未执行。")).toHaveLength(1);
    expect(screen.getByText("2 个联网结果未取得原文正文，未采用。")).toBeInTheDocument();
    expect(screen.getByRole("link", {name: "https://b.example/2"})).toBeInTheDocument();
    expect(screen.getByText("1 个联网结果发布时间无法确认或晚于资料截止日，未采用。")).toBeInTheDocument();
    expect(screen.getByText("其他资料或流程限制。")).toHaveAttribute("title", "brand_new_code:x");
    expect(screen.getByRole("listitem", {name: "其他资料或流程限制。"})).toBeInTheDocument();
    expect(screen.queryByRole("listitem", {name: /brand_new_code/})).toBeNull();
  });

  it("omits the limitation section when every saved coverage item is qualified", () => {
    const record = structuredClone(report);
    record.gaps = ["global_coverage:fundamentals:qualified", "global_coverage:price_history:qualified"];
    const {container} = render(<InsightReader record={record}/>);
    expect(container.querySelector(".ir-gaps")).toBeNull();
  });

  it("formats saved numbers and facts for reading while keeping raw details reachable", () => {
    expect(formatAmount("740401751.420000", "CNY")).toBe("7.40 亿元");
    expect(formatAmount("53600.5", "CNY")).toBe("5.36 万元");
    expect(formatAmount("812.3", "CNY")).toBe("812.30 元");
    expect(formatAmount("12.5", "CNY_YI")).toBe("12.50 亿元");
    expect(formatAmount("13.39", "CNY/share")).toBe("13.39 元/股");
    expect(formatAmount("0.50584807", "CNY/share")).toBe("0.5058 元/股");
    expect(formatAmount("-0.6279537738", "signed_return_fraction")).toBe("-62.80%");
    expect(formatAmount("22.3412", "%")).toBe("22.34%");
    expect(formatAmount("15.35", "multiple")).toBe("15.35 倍");
    expect(formatAmount("n/a", "CNY")).toBe("n/a CNY");
    expect(readableFact("合并财务明细：报告期 2025-09-30，购建长期资产支付的现金（cashflow.c_pay_acq_const_fiolta）= 740401751.420000 CNY。"))
      .toBe("合并财务明细：报告期 2025-09-30，购建长期资产支付的现金= 7.40 亿元。");
    expect(readableFact("合并财务字段：报告期 2025-09-30，income.revenue = 745000000.000000 CNY。", {"income.revenue": "营业收入"}))
      .toBe("合并财务字段：报告期 2025-09-30，营业收入 = 7.45 亿元。");
    expect(readableFact("合并财务字段：报告期 2025-09-30，income.unknown_field = 1 CNY。", {"income.revenue": "营业收入"}))
      .toBe("合并财务字段：报告期 2025-09-30，income.unknown_field = 1.00 元。");
    expect(readableFact("公司披露 2026-06-30（H1）净利润：本期 592085312.28，上年同期间 604489692.49 CNY；PDF 第 182 页，原表单位 元。"))
      .toBe("公司披露 2026-06-30（H1）净利润：本期 5.92 亿元，上年同期 6.04 亿元；PDF 第 182 页，原表单位 元。");
    expect(readableFact("公司披露 2026-06-30（H1）经营性应付项目的增加（减少以“－”号填：本期 176000000，上年同期间 37000000 CNY；PDF 第 182 页，原表单位 元。"))
      .toBe("公司披露 2026-06-30（H1）经营性应付项目增加：本期 1.76 亿元，上年同期 3700.00 万元；PDF 第 182 页，原表单位 元。");
    expect(readableFact("公司披露 2026-06-30（H1）其他：本期 未披露，上年同期间 未披露 CNY；PDF 第 182 页，原表单位 元。"))
      .toBe("公司披露 2026-06-30（H1）其他：本期 未披露，上年同期 未披露；PDF 第 182 页，原表单位 元。");
    expect(readableFact("公司披露 2026-06-30（H1）其他：本期 1000000，上年同期间 未披露 CNY；PDF 第 182 页，原表单位 元。"))
      .toBe("公司披露 2026-06-30（H1）其他：本期 100.00 万元，上年同期 未披露；PDF 第 182 页，原表单位 元。");
    expect(readableFact("公司经营披露：报告期 2026-06-30，product 分类“通信线缆”，revenue=1551939924.08，cost=1260314983.44，gross_margin_percent=18.79；代码计算毛利润（营业收入−营业成本）291624940.64 CNY，占同一product分类毛利润合计 21.3089%，不是净利润贡献；金额 CNY，百分比字段单位 %，原表见 PDF 第 24 页。"))
      .toBe("公司经营披露：报告期 2026-06-30，分产品“通信线缆”，营业收入 15.52 亿元，营业成本 12.60 亿元，毛利率 18.79%；代码计算毛利润（营业收入−营业成本）2.92 亿元，占分产品毛利润合计 21.31%，不是净利润贡献，原表见 PDF 第 24 页。");
    expect(readableRendered("最近保存收盘价为 002130.SZ · 2026-12-21 · 价格口径 qfq · 复权锚点 2026-12-21 · 已保存收盘价 13.8700元/股（行情观察）（002130.SZ · 2026-12-21 · 复权价口径 qfq），与区间一致（002130.SZ · 2026-12-01）"))
      .toBe("最近保存收盘价为 002130.SZ · 2026-12-21 · 价格口径 前复权 · 复权锚点 2026-12-21 · 已保存收盘价 13.8700元/股（行情观察），与区间一致（002130.SZ · 2026-12-01）");
    expect(readableFact("公司经营披露：报告期 2026-06-30，region 分类“海外地区”，revenue=575678120.44，prior_revenue=506862560.46，revenue_share_percent=12.37；金额 CNY，百分比字段单位 %，原表见 PDF 第 23 页。"))
      .toBe("公司经营披露：报告期 2026-06-30，分地区“海外地区”，营业收入 5.76 亿元，上年同期营业收入 5.07 亿元，收入占比 12.37%，原表见 PDF 第 23 页。");

    const record = structuredClone(report);
    const raw = "合并财务明细：报告期 2025-09-30，存货（balancesheet.inventories）= 1139055150.760000 CNY。";
    record.catalogs.operating_quality.evidence.push({ref: "E1", fact_id: "fact-a", text: raw, source_ids: ["source-a"]});
    record.catalogs.operating_quality.evidence.push({ref: "E2", fact_id: "fact-a", source_ids: ["source-a"],
      text: "合并财务字段：报告期 2025-09-30，income.revenue = 745000000.000000 CNY。"});
    record.catalogs.operating_quality.numbers.push({ref: "N1", anchor: {anchor_id: "num-a", definition_key: "financial.balancesheet.inventories",
      label: "存货", subject: "002130.SZ", basis: "actual_reported", value: "1139055150.760000", unit: "CNY", required_fact_ids: ["fact-a"],
      input_evidence_ids: ["source-a"], snapshot_id: "snapshot-a", metadata: {report_period: "2025-09-30", source_basis: "合并报表", check_id: "c-1"},
      lineage: {kind: "source", source_name: "sina.financial_detail"}, limitations: []}});
    record.insights[0].numeric_ids = ["num-a"];
    render(<InsightReader record={record}/>);
    fireEvent.click(screen.getByRole("button", {name: "查看保存依据（1 项来源）"}));
    const dialog = screen.getByRole("dialog", {name: "查看保存依据"});
    expect(within(dialog).getByText("E1：合并财务明细：报告期 2025-09-30，存货= 11.39 亿元。")).toHaveAttribute("title", raw);
    expect(within(dialog).getByText("E2：合并财务字段：报告期 2025-09-30，营业收入 = 7.45 亿元。")).toBeInTheDocument();
    expect(within(dialog).getByText("11.39 亿元")).toBeInTheDocument();
    expect(within(dialog).getByText("002130.SZ · 报告期 2025-09-30 · 口径 合并报表")).toBeInTheDocument();
    expect(dialog).not.toHaveTextContent('{"report_period"');
    const details = within(dialog).getByText("计算细节").closest("details")!;
    expect(details.open).toBe(false);
    expect(details).toHaveTextContent("sina.financial_detail");
  });

  it("opens [E*] citations in the evidence drawer and restores focus on Escape", () => {
    const record = structuredClone(report);
    record.catalogs.operating_quality.evidence.push({ref: "E1", fact_id: "fact-a", text: "披露事实", source_ids: ["source-a"]});
    record.insights[0].rendered = {...record.insights[0].rendered, claim: "客户结构仍需核查[E1]", reasoning: "依据[E1]，未知[E7]"};
    render(<InsightReader record={record}/>);
    expect(screen.getByRole("heading", {level: 4, name: /客户结构仍需核查/})).toHaveTextContent("客户结构仍需核查[E1]");
    expect(screen.getAllByRole("button", {name: "[E1]"})).toHaveLength(2);
    const cite = screen.getAllByRole("button", {name: "[E1]"})[1];
    expect(cite).toHaveAttribute("title", "披露事实");
    expect(screen.queryByRole("button", {name: "[E7]"})).toBeNull();
    cite.focus();
    fireEvent.click(cite);
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("E1：披露事实")).toHaveClass("is-focus");
    const close = within(dialog).getByRole("button", {name: "关闭依据"});
    expect(close).toHaveFocus();
    const link = within(dialog).getByRole("link", {name: "打开公开来源 ↗"});
    fireEvent.keyDown(document, {key: "Tab", shiftKey: true});
    expect(link).toHaveFocus();
    fireEvent.keyDown(document, {key: "Tab"});
    expect(close).toHaveFocus();
    fireEvent.keyDown(document, {key: "Escape"});
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.querySelector(".ir-drawer-backdrop")).toBeNull();
    expect(cite).toHaveFocus();
  });

  it("renders inline numbers compactly with a marker that opens their saved context", () => {
    const record = structuredClone(report);
    record.catalogs.operating_quality.numbers.push({ref: "N1", anchor: inventory});
    record.insights[0].numeric_ids = ["num.inventory"];
    record.insights[0].rendered = {...record.insights[0].rendered, claim: `存货余额${inventoryText}上升`, reasoning: `存货${inventoryText}。`};
    render(<InsightReader record={record}/>);
    expect(document.querySelector(".ir-insight h4")).toHaveTextContent("存货余额11.39 亿元ⓘ上升");
    expect(document.body.textContent).not.toContain("期间长度未另行认定");
    const marks = screen.getAllByRole("button", {name: /^查看数值口径：存货 11\.39 亿元（实际披露） · 002130\.SZ · 报告期 2025-09-30/});
    expect(marks).toHaveLength(2);
    expect(marks[0].getAttribute("title")).toBe("存货 11.39 亿元（实际披露） · 002130.SZ · 报告期 2025-09-30 · 口径 合并报表，期间长度未另行认定");
    fireEvent.click(marks[1]);
    const dialog = screen.getByRole("dialog", {name: "查看数值依据"});
    expect(within(dialog).getByText("存货").closest("section")).toHaveClass("is-focus");
    expect(within(dialog).getByText(/报告期 2025-09-30/)).toBeTruthy();
    expect(within(dialog).getByRole("heading", {level: 3}).nextElementSibling).toHaveTextContent("存货余额11.39 亿元上升");
  });

  it("titles a check-status number in Chinese with its clean row label", () => {
    const record = structuredClone(report);
    const receivables = {...payables, anchor_id: "num.receivables", definition_key: "official.cash_bridge.operating_receivables.previous",
      label: "经营性应收项目的减少（增加以“－”号填", value: "-281886839",
      metadata: {...payables.metadata, check_id: "cash_conversion", check_status: "conflict"}};
    const text = "002130.SZ · 2025-06-30（H1） · 上年同期 · 检查状态 conflict · 经营性应收项目的减少（增加以“－”号填 -2.82亿元（会计核查，不证明经济因果）";
    record.catalogs.operating_quality.numbers.push({ref: "N1", anchor: receivables});
    record.insights[0].numeric_ids = ["num.receivables"];
    record.insights[0].rendered = {...record.insights[0].rendered, claim: `上年同期经营性应收调整为${text}`};
    render(<InsightReader record={record}/>);
    expect(document.querySelector(".ir-insight h4")).toHaveTextContent("上年同期经营性应收调整为-2.82 亿元ⓘ");
    const title = screen.getByRole("button", {name: /^查看数值口径：/}).getAttribute("title");
    expect(title).toBe("经营性应收项目减少 -2.82 亿元（会计核查，不证明经济因果） · 002130.SZ · 期间 H1 · 页码 182 · 报告期 2025-06-30 · 上年同期 · 检查状态 存在冲突");
    expect(title).not.toMatch(/conflict|号填/);
  });

  it("closes the evidence drawer on Escape from any target and leaves no backdrop", () => {
    render(<InsightReader record={report}/>);
    const open = screen.getByRole("button", {name: "查看保存依据（1 项来源）"});
    fireEvent.click(open);
    fireEvent.keyDown(screen.getByText("原始披露支持片段"), {key: "Escape"});
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.querySelector(".ir-drawer-backdrop")).toBeNull();
    fireEvent.click(open);
    fireEvent.keyDown(window, {key: "Escape"});
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.querySelector(".ir-drawer-backdrop")).toBeNull();
    fireEvent.click(open);
    fireEvent.click(document.querySelector(".ir-drawer-backdrop")!);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows saved web excerpts without page residue and keeps the saved text reachable", () => {
    const record = structuredClone(report);
    const raw = "公司公布年度报告。![](//i.sso.sina.com.cn/x.png)[证券之星](javascript:;)";
    const source = record.catalogs.operating_quality.sources[0];
    record.catalogs.operating_quality.sources[0] = {...source, evidence_id: "web.a", content: {...source.content!, text: raw},
      limitations: ["web_residue_removed"]};
    record.catalogs.operating_quality.evidence.push({ref: "E1", fact_id: "fact-a", text: `来源《公告》载明：${raw}`, source_ids: ["web.a"]});
    record.insights[0].source_ids = ["web.a"];
    render(<InsightReader record={record}/>);
    fireEvent.click(screen.getByRole("button", {name: "查看保存依据（1 项来源）"}));
    const dialog = screen.getByRole("dialog", {name: "查看保存依据"});
    expect(within(dialog).getByText("E1：来源《公告》载明：公司公布年度报告。证券之星")).toHaveAttribute("title", `来源《公告》载明：${raw}`);
    expect(within(dialog).getByText("公司公布年度报告。证券之星", {selector: "pre"})).toBeInTheDocument();
    const saved = within(dialog).getByText("查看保存原文").closest("details")!;
    expect(saved.open).toBe(false);
    expect(saved.querySelector("pre")?.textContent).toBe(raw);
    expect(within(dialog).getByText("已去除网页导航与图片残留，非逐字原文")).toHaveAttribute("title", "web_residue_removed");
  });

  it("names structured sources in Chinese and keeps their raw fields collapsed", () => {
    const record = structuredClone(report);
    const raw = '{"body_coverage":"partial","document_id":"1225495716","row":{"revenue":"1551939924.08"}}';
    const source = record.catalogs.operating_quality.sources[0];
    record.catalogs.operating_quality.sources[0] = {...source, source_name: "cninfo.operating_detail", content: {...source.content!, kind: "source_fields", text: raw,
      locator_label: `2026年半年度报告 · PDF 第 24 页 · 文档 1225495716 · SHA256 ${"a".repeat(64)}`}};
    render(<InsightReader record={record}/>);
    fireEvent.click(screen.getByRole("button", {name: "查看保存依据（1 项来源）"}));
    const dialog = screen.getByRole("dialog", {name: "查看保存依据"});
    expect(within(dialog).getByText("巨潮定期报告经营明细")).toHaveAttribute("title", "cninfo.operating_detail");
    expect(within(dialog).getByText("定位：2026年半年度报告 · PDF 第 24 页")).toBeInTheDocument();
    const details = within(dialog).getByText("原始数据").closest("details")!;
    expect(details.open).toBe(false);
    expect(JSON.parse(details.querySelector("pre")!.textContent!)).toEqual(JSON.parse(raw));
    expect(sourceLabel("web.xueqiu.com")).toBe("网页 · xueqiu.com");
    expect(sourceLabel("cninfo.numeric_row.v2")).toBe("巨潮定期报告数值行");
  });

  it("labels source limitations in Chinese and hides internal routing tags", () => {
    const record = structuredClone(report);
    record.catalogs.operating_quality.sources[0].limitations = ["source_reported_not_independently_verified", "selected_web_excerpt",
      "native_dimension:operating_quality", "web_capability:context", "provider_date_estimate",
      "announcement_list_title_not_body_or_implementation_proof", "official_numeric_layout_not_admitted", "unknown_new_code"];
    render(<InsightReader record={record}/>);
    fireEvent.click(screen.getByRole("button", {name: "查看保存依据（1 项来源）"}));
    const dialog = screen.getByRole("dialog", {name: "查看保存依据"});
    expect(within(dialog).getByText("来源自述，未经独立核实")).toHaveAttribute("title", "source_reported_not_independently_verified");
    expect(within(dialog).getByRole("listitem", {name: "来源自述，未经独立核实"})).toBeInTheDocument();
    expect(within(dialog).getByText("网页选段，非全文")).toBeInTheDocument();
    expect(within(dialog).getByText("发布日期为搜索服务估计")).toBeInTheDocument();
    expect(within(dialog).getByText("仅为公告目录标题，不代表正文内容或已实施")).toBeInTheDocument();
    expect(within(dialog).getByText("官方 PDF 中的数值表未能可靠解析，未采用其中数值")).toBeInTheDocument();
    expect(within(dialog).getByText("其他使用限制")).toHaveAttribute("title", "unknown_new_code");
    expect(dialog.textContent).not.toMatch(/native_dimension|web_capability|selected_web_excerpt/);
  });

  it("keeps superseded Insights out of the current reading flow", () => {
    const record = structuredClone(report);
    record.insights.push({...record.insights[0],insight_id:"insight-old",status:"excluded",
      rendered:{claim:"已撤回的旧观点",reasoning:"旧推理",limitations:"旧局限"}});
    const {container} = render(<InsightReader record={record}/>);
    const archived = container.querySelector<HTMLDetailsElement>(".ir-archived")!;
    expect(archived.open).toBe(false);
    expect(archived).toHaveTextContent("已撤回的旧观点");
    expect(container.querySelector(".ir-insight-list > .ir-insight")).toHaveTextContent("客户结构仍需核查");
  });

  it("routes the new public contract from the maintained research page", () => {
    render(<NativeResearchPage runId="run-a" ticker={report.ticker} status="completed" state={null}
      response={{ state: "insight_ready", schema_version: 1, run_id: "run-a", record: report }} loading={false} error={false}
      onOpenAudit={vi.fn()} onCancel={vi.fn()} onRetry={vi.fn()} onResume={vi.fn()} onNewResearch={vi.fn()}/>);
    expect(screen.getByText("客户结构仍需核查")).toBeTruthy();
    expect(screen.queryByText(/没有合格的已发布研究记录/)).toBeNull();
    expect(screen.getByRole("heading", {level: 2, name: "002130.SZ"})).toBeInTheDocument();
  });

  it("titles the report with the saved company name and code", () => {
    const record = {...structuredClone(report), company_basics: {schema_version: "company-basics-v1" as const, company_name: "沃尔核材",
      introduction: [], fundamentals: [], quantitative: [], gaps: []}};
    render(<NativeResearchPage runId="run-a" ticker={report.ticker} status="completed" state={null}
      response={{ state: "insight_ready", schema_version: 1, run_id: "run-a", record }} loading={false} error={false}
      onOpenAudit={vi.fn()} onCancel={vi.fn()} onRetry={vi.fn()} onResume={vi.fn()} onNewResearch={vi.fn()}/>);
    expect(screen.getByRole("heading", {level: 2, name: "沃尔核材 002130.SZ"})).toBeInTheDocument();
  });
});
