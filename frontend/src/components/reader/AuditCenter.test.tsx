import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AuditDetailDTO, AuditSummaryDTO, AuditUsageRowDTO, ReaderProcessDTO, InsightReportDTO } from "../../api/contracts";
import { useAuditDetail, useAuditResearch, useAuditSummary } from "../../hooks/useAudit";
import { AuditCenter } from "./AuditCenter";

vi.mock("../../hooks/useAudit", () => ({
  useAuditSummary: vi.fn(),
  useAuditDetail: vi.fn(),
  useAuditResearch: vi.fn(),
}));

const mockedSummary = vi.mocked(useAuditSummary);
const mockedDetail = vi.mocked(useAuditDetail);
const mockedResearch = vi.mocked(useAuditResearch);
const refresh = vi.fn();
const retry = vi.fn();
let narrow = false;
const mediaListeners = new Set<(event: MediaQueryListEvent) => void>();

const summary: AuditSummaryDTO = {
  schema_version: 1,
  run_id: "run_audit_ui",
  source_sequence: 24,
  availability: "partial",
  reason_code: "terminal_data_incomplete",
  run: {
    item_id: "run",
    status: "completed",
    ticker: "000338.SZ",
    mode: "company_research",

    created_at: "2026-08-11T00:00:00Z",
    completed_at: "2026-08-11T00:01:00Z",
    duration_ms: 60000,
    llm_provider: "openai",
    quick_think_llm: "gpt-4.1-mini",
    deep_think_llm: "gpt-4.1",
    data_quality: "limited",
  },
  counts: { stages: 6, roles: 1, turns: 1, model_calls: 1, tool_calls: 1, artifacts: 1, prompts: 1, configs: 1, reports: 1 },
  sections: [
    { section_id: "overview", availability: "ready", reason_code: null, item_count: 1 },
    { section_id: "roles", availability: "ready", reason_code: null, item_count: 1 },
    { section_id: "capabilities", availability: "not_recorded", reason_code: "not_recorded", item_count: 0 },
    { section_id: "tools", availability: "ready", reason_code: null, item_count: 1 },
    { section_id: "artifacts", availability: "ready", reason_code: null, item_count: 1 },
    { section_id: "prompt_config", availability: "ready", reason_code: null, item_count: 2 },
  ],
  stage_navigation: [
    {
      stage_id: "research",
      label: "研究辩论",
      status: "completed",
      availability: "ready",
      reason_code: null,
      related_selections: [{ kind: "role", id: "native.operating_quality" }],
    },
  ],
  roles: [
    { item_id: "native.operating_quality", actor_id: "native.operating_quality", label: "Fundamentals Analyst", status: "completed", turn_count: 1, model_call_count: 1, duration_ms: 900 },
  ],
  capabilities: [],
  tools: [
    { item_id: "tool-1", tool_name: "get_market_data", status: "committed", execution_count: 1, cache_status: "not_recorded", failure_code: null },
  ],
  artifacts: [
    { item_id: "report-1", label: "Report Final", artifact_kind: "report-final", media_type: "text/markdown", byte_size: 128, producer_stage: "portfolio", content_exposure: "safe_inline", is_report: true },
  ],
  prompts: [
    { item_id: "prompt-1", label: "Prompt snapshot", actor_id: "native.operating_quality", model_call_id: "model-1", redaction_status: "redacted", byte_size: 80 },
  ],
  configs: [
    { item_id: "config-1", label: "Effective config", actor_id: "native.operating_quality", model_call_id: null, redaction_status: "redacted", byte_size: 90 },
  ],
};

const detail: AuditDetailDTO = {
  schema_version: 1,
  run_id: summary.run_id,
  source_sequence: summary.source_sequence,
  selection: { kind: "role", id: "native.operating_quality" },
  availability: "ready",
  reason_code: null,
  title: "Fundamentals Analyst",
  facts: [{ label: "状态", value: "completed" }],
  related_selections: [],
  content: { mode: "none", media_type: null, byte_size: null, redaction_status: "clean", text: null, download_url: null },
};

function setNarrow(next: boolean): void {
  narrow = next;
  const event = { matches: next, media: "(max-width: 1399px)" } as MediaQueryListEvent;
  for (const listener of mediaListeners) listener(event);
}

describe("AuditCenter", () => {
  beforeEach(() => {
    narrow = false;
    mediaListeners.clear();
    refresh.mockReset();
    retry.mockReset();
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: narrow,
        media: query,
        onchange: null,
        addEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => mediaListeners.add(listener),
        removeEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => mediaListeners.delete(listener),
        addListener: vi.fn(),
        removeListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });
    mockedSummary.mockReturnValue({ summary, loading: false, refreshing: false, error: null, refresh });
    mockedDetail.mockReturnValue({ detail, loading: false, error: null, retry });
    mockedResearch.mockReturnValue({ process: null, record: {state:"unavailable", schema_version:1, run_id:summary.run_id, reason_code:"not_published"}, loading:false, error:false, retry });
  });

  it("opens research checks first and keeps technical sections behind an explicit entry", async () => {
    const trigger = document.createElement("button");
    document.body.append(trigger);
    const { rerender } = render(
      <AuditCenter runId={summary.run_id} open={false} context={null} returnFocus={trigger} onClose={vi.fn()} />,
    );
    expect(screen.queryByRole("dialog", { name: "审计中心" })).toBeNull();
    expect(mockedSummary).toHaveBeenLastCalledWith(summary.run_id, false);

    rerender(
      <AuditCenter runId={summary.run_id} open context={{section:"overview"}} returnFocus={trigger} onClose={vi.fn()} />,
    );
    expect(await screen.findByRole("dialog", { name: "审计中心" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Prompt 与配置/ })).toBeNull();
    expect(screen.getByText("已保存报告，当前研究正文未能核验")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /技术排查/ }));
    expect(screen.getAllByRole("button", { name: /概览|角色|能力|工具|产物|Prompt 与配置/ })).toHaveLength(6);
    expect(mockedDetail).toHaveBeenLastCalledWith(summary.run_id, summary.source_sequence, null, refresh);
    await waitFor(() => expect(screen.getByRole("button", { name: "关闭审计中心" })).toHaveFocus());
    trigger.remove();
  });

  it("uses entry context only as a highlight, then applies layered Escape and focus return", async () => {
    const close = vi.fn();
    const returnFocus = document.createElement("button");
    document.body.append(returnFocus);
    render(
      <AuditCenter
        runId={summary.run_id}
        open
        context={{ section: "roles", itemId: "native.operating_quality" }}
        returnFocus={returnFocus}
        onClose={close}
      />,
    );
    const role = screen.getByRole("button", { name: /经营研究/ });
    expect(role).toHaveAttribute("data-highlighted", "true");
    expect(mockedDetail).toHaveBeenLastCalledWith(summary.run_id, summary.source_sequence, null, refresh);

    fireEvent.click(role);
    expect(mockedDetail).toHaveBeenLastCalledWith(
      summary.run_id,
      summary.source_sequence,
      { kind: "role", id: "native.operating_quality" },
      refresh,
    );
    fireEvent.keyDown(window, { key: "Escape" });
    expect(close).not.toHaveBeenCalled();
    await waitFor(() => expect(role).toHaveFocus());
    fireEvent.keyDown(window, { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
    expect(returnFocus).toHaveFocus();
    returnFocus.remove();
  });

  it("turns detail into an inner modal overlay below 1400px and restores its trigger", async () => {
    act(() => setNarrow(true));
    render(
      <AuditCenter runId={summary.run_id} open context={{ section: "roles" }} returnFocus={null} onClose={vi.fn()} />,
    );
    const role = screen.getByRole("button", { name: /经营研究/ });
    fireEvent.click(role);
    const overlay = screen.getByRole("dialog", { name: "审计详情" });
    expect(overlay).toHaveAttribute("aria-modal", "true");
    expect(screen.getByTestId("audit-browser")).toHaveAttribute("aria-hidden", "true");
    await waitFor(() => expect(screen.getByRole("button", { name: "返回审计列表" })).toHaveFocus());
    fireEvent.click(screen.getByRole("button", { name: "返回审计列表" }));
    expect(screen.queryByRole("dialog", { name: "审计详情" })).toBeNull();
    await waitFor(() => expect(role).toHaveFocus());
  });

  it("renders safe unavailable and retry states without raw fallback", () => {
    mockedSummary.mockReturnValue({
      summary: { ...summary, availability: "unavailable", reason_code: "projection_failed" },
      loading: false,
      refreshing: false,
      error: new Error("private backend failure"),
      refresh,
    });
    render(
      <AuditCenter runId={summary.run_id} open context={null} returnFocus={null} onClose={vi.fn()} />,
    );
    expect(screen.getByText("审计摘要当前不可用")).toBeInTheDocument();
    expect(screen.queryByText("private backend failure")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "重新读取审计摘要" }));
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("keeps native authorization lower bounds and missing counts distinct from zero", () => {
    const complete = (value: number) => ({ value, completeness: "complete" as const, basis: "budget_dispatch_authorization" });
    const missing = { value: null, completeness: "not_recorded" as const, basis: "sdk_dispatch_authorization" };
    const lower = { value: 5, completeness: "known_lower_bound" as const, basis: "sdk_dispatch_authorization" };
    mockedSummary.mockReturnValue({ summary: { ...summary, counts: { ...summary.counts, turns: null, model_calls: 5, native_counts: {
      main_budget: complete(5), repair_budget: complete(0), sdk_main: lower, sdk_repair: missing, sdk_total: lower,
      data_capability: complete(17), data_http: complete(35),
    }}}, loading: false, refreshing: false, error: null, refresh });
    render(<AuditCenter runId={summary.run_id} open context={null} returnFocus={null} onClose={vi.fn()} />);
    expect(screen.queryByText(/预算授权/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /技术排查/ }));
    expect(screen.getByText(/结构化修复预算授权：0/)).toBeInTheDocument();
    expect(screen.getByText(/SDK 主发出授权：至少 5.*修复：未记录/)).toBeInTheDocument();
    expect(screen.getByText(/SDK 合计：至少 5/)).toBeInTheDocument();
    expect(screen.getByText("未记录")).toBeInTheDocument();
  });

  it("explains unpublished failed roles without presenting technical counts or waiting for publication", () => {
    const count = {value:0,completeness:"complete",basis:"test"} as const;
    const process: ReaderProcessDTO = {schema_version:1,run_id:summary.run_id,source_sequence:24,profile:"evidence_v1",workflow_version:"evidence-production-v9",availability:"partial",reason_code:"publication_pending",question_origin:"default",primary_selection:"not_recorded",counts:{main_budget:count,repair_budget:count,sdk_main:count,sdk_repair:count,sdk_total:count,data_capability:count,data_http:count},source_failures:[],roles:[
      {role_key:"operating_quality",actor_id:"native.operating_quality",label:"经营研究",origin:"model",purpose:"经营研究",status:"failed",output_availability:"not_recorded",reason_code:"publication_pending",output_count:null,output_sequence:null,main_budget:count,sdk_main:count,sdk_repair:count},
      {role_key:"event_context",actor_id:"native.event_context",label:"事件研究",origin:"model",purpose:"事件研究",status:"completed",output_availability:"insight_stage_available",reason_code:"publication_pending",output_count:null,output_sequence:null,main_budget:count,sdk_main:count,sdk_repair:count},
    ],model_failures:[{stage:"operating_quality",category:"schema_validation",upstream_status:null,upstream_code:null,request_id:null,safe_message:"研究输出未通过格式与字段校验。",action:"retry_later"}]};
    mockedSummary.mockReturnValue({summary:{...summary,run:{...summary.run,status:"failed"},counts:{...summary.counts,reports:0,artifacts:205}},loading:false,refreshing:false,error:null,refresh});
    mockedResearch.mockReturnValue({process,record:{state:"unavailable",schema_version:1,run_id:summary.run_id,reason_code:"not_published"},loading:false,error:false,retry});
    render(<AuditCenter runId={summary.run_id} open context={{section:"overview"}} returnFocus={null} onClose={vi.fn()} />);
    expect(screen.getByText("本次未发布研究报告")).toBeInTheDocument();
    expect(screen.getByText("研究输出未通过格式与字段校验。")).toBeInTheDocument();
    expect(screen.getByText("阶段观点已保存，尚未发布总体判断")).toBeInTheDocument();
    expect(screen.queryByText(/SDK|预算授权|等待发布|205/)).toBeNull();
  });

  it("keeps a published partial report's limitations visible", () => {
    const record: InsightReportDTO = {schema_version:"insight-research-v1",construction:"native",run_id:summary.run_id,ticker:"000338.SZ",mode:"company_research",analysis_date:"2026-08-11",catalogs:{},insights:[],reviews:[],responses:[],synthesis:null,gaps:["operating_quality_partial", "global_coverage:operating_detail:partial", "global_gap:operating_detail:document_selected_excerpts_only"],stages:{},focus_question:null,focus_insights:[],superseded_ids:[],search_requests:{}};
    mockedResearch.mockReturnValue({process:null,record:{state:"insight_ready",schema_version:1,run_id:summary.run_id,record},loading:false,error:false,retry});
    render(<AuditCenter runId={summary.run_id} open context={null} returnFocus={null} onClose={vi.fn()} />);
    // A published record without synthesis is not presented as a complete research report.
    expect(screen.getByText("已发布专项研究，未形成总体判断")).toBeInTheDocument();
    expect(screen.getByText(/本次没有总体判断或默认评级/)).toBeInTheDocument();
    expect(screen.queryByText("已发布研究报告")).toBeNull();
    expect(screen.getByText("经营研究部分输出未形成可采纳观点。")).toHaveAttribute("title", "operating_quality_partial");
    expect(screen.getByRole("listitem", {name: "经营研究部分输出未形成可采纳观点。"})).toBeInTheDocument();
    expect(screen.queryByRole("listitem", {name: /operating_quality_partial|global_/})).toBeNull();
    expect(screen.getByText("官方经营与财务明细：部分可用。公告正文只保存了选定页摘录，不是全文。")).toBeInTheDocument();
    expect(screen.queryByText(/global_coverage/)).toBeNull();
    expect(screen.getByText("部分资料未获取或只部分可用，见下列限制。")).toBeInTheDocument();
    expect(screen.queryByText(/未记录额外的来源获取失败|未列出未知项/)).toBeNull();
  });

  it("states missing gaps and failed stages only when the saved data says so", () => {
    const count = {value:0,completeness:"complete",basis:"test"} as const;
    const role = {actor_id:"native.x",label:"",origin:"model",purpose:"",reason_code:null,output_count:null,output_sequence:null,main_budget:count,sdk_main:count,sdk_repair:count} as const;
    const process: ReaderProcessDTO = {schema_version:1,run_id:summary.run_id,source_sequence:24,profile:"evidence_v1",workflow_version:"evidence-production-v9",availability:"ready",reason_code:null,question_origin:"default",primary_selection:"not_recorded",counts:{main_budget:count,repair_budget:count,sdk_main:count,sdk_repair:count,sdk_total:count,data_capability:count,data_http:count},source_failures:[],roles:[
      {...role,role_key:"market_context",status:"completed",output_availability:"available"},
      {...role,role_key:"response_market_context",status:"failed",output_availability:"available"},
    ],model_failures:[]};
    const record: InsightReportDTO = {schema_version:"insight-research-v1",construction:"native",run_id:summary.run_id,ticker:"000338.SZ",mode:"company_research",analysis_date:"2026-08-11",catalogs:{},insights:[],reviews:[],responses:[],synthesis:null,gaps:[],stages:{},focus_question:null,focus_insights:[],superseded_ids:[],search_requests:{}};
    mockedResearch.mockReturnValue({process,record:{state:"insight_ready",schema_version:1,run_id:summary.run_id,record},loading:false,error:false,retry});
    render(<AuditCenter runId={summary.run_id} open context={null} returnFocus={null} onClose={vi.fn()} />);
    expect(screen.getByText("未记录资料获取缺口或流程限制；这不能证明公司没有风险。")).toBeInTheDocument();
    expect(screen.getAllByText("已发布，可回顾")).toHaveLength(1);
    expect(screen.getByText("本环节未完成，未形成可采用的结果")).toBeInTheDocument();
  });

  it("names technical stages with the shared Chinese role labels", () => {
    mockedSummary.mockReturnValue({summary:{...summary,stage_navigation:[
      {...summary.stage_navigation[0], stage_id:"native.market_context", label:"Market context", status:"skipped"},
      {...summary.stage_navigation[0], stage_id:"native.evidence", label:"Evidence freeze"}]},loading:false,refreshing:false,error:null,refresh});
    render(<AuditCenter runId={summary.run_id} open context={null} returnFocus={null} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /技术排查/ }));
    expect(screen.getByText("估值与市场")).toBeInTheDocument();
    expect(screen.getByText("证据冻结")).toBeInTheDocument();
    expect(screen.getByText("已跳过")).toBeInTheDocument();
    expect(screen.queryByText(/Market context|Evidence freeze|skipped/)).toBeNull();
    expect(screen.getByText("运行 · 已完成")).toBeInTheDocument();
    expect(screen.getByText("公司研究")).toBeInTheDocument();
    expect(screen.queryByText(/RUN|COMPLETED|company_research/)).toBeNull();
    expect(screen.getByText("目录")).toBeInTheDocument();
    expect(screen.getByText("审计中心 · 研究检查")).toBeInTheDocument();
    expect(screen.queryByText(/Audit Center|Index|seq \d/i)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Prompt 与配置/ }));
    expect(screen.getByText("Prompt 快照")).toBeInTheDocument();
    expect(screen.getByText("生效配置")).toBeInTheDocument();
    expect(screen.getAllByText(/已脱敏/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Prompt snapshots|· redacted/)).toBeNull();
  });

  it("shows a neutral state while the research record is still loading", () => {
    mockedResearch.mockReturnValue({process:null,record:null,loading:true,error:false,retry});
    render(<AuditCenter runId={summary.run_id} open context={null} returnFocus={null} onClose={vi.fn()} />);
    expect(screen.getByText("正在核对研究结果…")).toBeInTheDocument();
    expect(screen.queryByText(/未能核验/)).toBeNull();
    expect(screen.getByText("正在读取环节记录…")).toBeInTheDocument();
    expect(screen.queryByText(/没有可核验的研究环节记录/)).toBeNull();
  });

  it("counts effective insights separately from revised history", () => {
    const insight = (insight_id: string, status: "accepted" | "pending" | "excluded") => ({ insight_id, status }) as InsightReportDTO["insights"][number];
    const record: InsightReportDTO = {schema_version:"insight-research-v1",construction:"native",run_id:summary.run_id,ticker:"000338.SZ",mode:"company_research",analysis_date:"2026-08-11",catalogs:{},
      insights:[insight("i1","accepted"),insight("i2","accepted"),insight("i3","excluded"),insight("i4","accepted"),insight("i5","pending")],
      reviews:[],responses:[],synthesis:null,gaps:[],stages:{},focus_question:null,focus_insights:[],superseded_ids:["i4"],search_requests:{}};
    mockedResearch.mockReturnValue({process:null,record:{state:"insight_ready",schema_version:1,run_id:summary.run_id,record},loading:false,error:false,retry});
    render(<AuditCenter runId={summary.run_id} open context={null} returnFocus={null} onClose={vi.fn()} />);
    expect(screen.getByText("已发布记录包含 2 项有效观点（另有 2 项已修订或撤回的历史版本）、1 项待验证观点、0 条审阅；数量不代表覆盖充分。")).toBeInTheDocument();
  });

  it("shows per-stage model usage with unknown usage never counted as zero", () => {
    const metric = (value: number | null, known_attempts: number) => ({ value, known_attempts });
    const row = (stage_id: AuditUsageRowDTO["stage_id"], label: string, calls: number, failed_calls: number,
      input: [number | null, number], output: [number | null, number], cached: [number | null, number], ms: [number | null, number]): AuditUsageRowDTO => ({
      stage_id, label, calls, failed_calls, input_tokens: metric(...input), output_tokens: metric(...output),
      cached_tokens: metric(...cached), elapsed_ms: metric(...ms) });
    mockedSummary.mockReturnValue({ summary: { ...summary, counts: { ...summary.counts, model_usage: {
      stages: [
        row("initial_research", "初次专项研究", 3, 1, [4000, 2], [300, 2], [500, 2], [5000, 2]),
        row("decision_verification", "决策核验", 1, 0, [30, 1], [3, 1], [null, 0], [2500, 1]),
      ],
      research_total: row("research_total", "研究合计", 4, 1, [4030, 3], [303, 3], [500, 2], [75500, 3]),
      explanation: row("plain_explanation", "通俗解读", 2, 1, [70, 1], [7, 1], [null, 0], [null, 0]),
    }}}, loading: false, refreshing: false, error: null, refresh });
    render(<AuditCenter runId={summary.run_id} open context={null} returnFocus={null} onClose={vi.fn()} />);
    expect(screen.queryByText("模型用量（按阶段）")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /技术排查/ }));
    const initial = screen.getByRole("row", { name: /初次专项研究/ });
    expect(initial).toHaveTextContent("3（失败 1）");
    expect(initial).toHaveTextContent("至少 4,000（2/3 次有记录）");
    expect(screen.getByRole("row", { name: /决策核验/ })).toHaveTextContent("未知");
    expect(screen.getByRole("row", { name: /研究合计/ })).toHaveTextContent("1 分 16 秒");
    const explained = screen.getByRole("row", { name: /通俗解读/ });
    expect(explained).toHaveTextContent("至少 70（1/2 次有记录）");
    expect(explained).not.toHaveTextContent(/\b0 秒/);
    expect(screen.queryByText(/研究阶段用量未记录/)).toBeNull();
  });

  it("does not turn an unreadable record into a missing publication", () => {
    mockedSummary.mockReturnValue({summary:{...summary,counts:{...summary.counts,reports:0}},loading:false,refreshing:false,error:null,refresh});
    mockedResearch.mockReturnValue({process:null,record:{state:"unavailable",schema_version:1,run_id:summary.run_id,reason_code:"corrupt"},loading:false,error:false,retry});
    render(<AuditCenter runId={summary.run_id} open context={null} returnFocus={null} onClose={vi.fn()} />);
    expect(screen.getByText("研究记录未通过读取核验")).toBeInTheDocument();
    expect(screen.queryByText("本次未发布研究报告")).toBeNull();
  });
});
