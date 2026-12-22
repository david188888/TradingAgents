import { ROLE_LABELS_ZH } from "../../domain/roles";
import { countLabel, STATUS_LABELS } from "../../domain/readerExplanation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  AuditArtifactSummaryDTO,
  AuditModelUsageDTO,
  AuditUsageMetricDTO,
  AuditSelectionDTO,
  AuditSummaryDTO,
} from "../../api/contracts";
import { useAuditDetail, useAuditResearch, useAuditSummary } from "../../hooks/useAudit";
import { AuditDetailPanel, EXPOSURE_LABELS, REDACTION_LABELS } from "./AuditDetailPanel";
import { AuditResearchOverview } from "./AuditResearchOverview";

export type AuditSectionId =
  | "overview"
  | "roles"
  | "capabilities"
  | "tools"
  | "artifacts"
  | "prompt_config";

export interface AuditEntryContext {
  section: AuditSectionId;
  itemId?: string;
  stageId?: string;
}

export type AuditOpenHandler = (
  context: AuditEntryContext,
  trigger: HTMLElement,
) => void;

export interface AuditCenterProps {
  runId: string;
  open: boolean;
  context: AuditEntryContext | null;
  returnFocus: HTMLElement | null;
  onClose(): void;
}

const SECTION_LABELS: Record<AuditSectionId, string> = {
  overview: "概览",
  roles: "角色",
  capabilities: "能力",
  tools: "工具",
  artifacts: "产物",
  prompt_config: "Prompt 与配置",
};

const FOCUSABLE = [
  "button:not([disabled])",
  "a[href]",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

function useNarrowAudit(): boolean {
  const [narrow, setNarrow] = useState(() => (
    typeof window.matchMedia === "function"
      ? window.matchMedia("(max-width: 1399px)").matches
      : false
  ));
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const query = window.matchMedia("(max-width: 1399px)");
    const change = (event: MediaQueryListEvent): void => setNarrow(event.matches);
    setNarrow(query.matches);
    query.addEventListener("change", change);
    return () => query.removeEventListener("change", change);
  }, []);
  return narrow;
}

function statusLabel(value: string): string {
  return {
    completed: "已完成",
    failed: "失败",
    cancelled: "已取消",
    interrupted: "已中断",
    running: "执行中",
    skipped: "已跳过",
    not_started: "未开始",
    not_reached: "未执行",
    unknown: "未记录",
    ready: "可用",
    partial: "部分可用",
    unavailable: "不可用",
    not_recorded: "未记录",
    degraded: "已降级",
    committed: "已提交",
  }[value] ?? value;
}

function restoreFocus(target: HTMLElement | null): void {
  if (target?.isConnected) {
    const inertAncestor = target.closest("[inert]") as (HTMLElement & { inert: boolean }) | null;
    if (inertAncestor !== null) {
      inertAncestor.inert = false;
      inertAncestor.removeAttribute("aria-hidden");
    }
    target.focus({ preventScroll: true });
    return;
  }
  const fallback = document.querySelector<HTMLElement>(".reader-surface h2, main");
  if (fallback !== null) {
    if (!fallback.hasAttribute("tabindex")) fallback.setAttribute("tabindex", "-1");
    fallback.focus({ preventScroll: true });
  }
}

export function AuditCenter({
  runId,
  open,
  context,
  returnFocus,
  onClose,
}: AuditCenterProps): JSX.Element | null {
  const [section, setSection] = useState<AuditSectionId>(context?.section ?? "overview");
  const [selection, setSelection] = useState<AuditSelectionDTO | null>(null);
  const [technical, setTechnical] = useState(Boolean(context && (context.section !== "overview" || context.stageId)));
  const closeRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const browserRef = useRef<HTMLDivElement>(null);
  const detailTriggerRef = useRef<HTMLElement | null>(null);
  const narrow = useNarrowAudit();
  const summaryState = useAuditSummary(runId, open);
  const sourceSequence = summaryState.summary?.source_sequence ?? null;
  const research = useAuditResearch(runId, sourceSequence, open && !technical && sourceSequence !== null);
  const detailState = useAuditDetail(
    runId,
    sourceSequence,
    selection,
    summaryState.refresh,
  );

  useEffect(() => {
    if (!open) return;
    setSection(context?.section ?? "overview");
    setTechnical(Boolean(context && (context.section !== "overview" || context.stageId)));
    setSelection(null);
    detailTriggerRef.current = null;
    window.setTimeout(() => {
      if (detailTriggerRef.current === null) {
        closeRef.current?.focus({ preventScroll: true });
      }
    }, 0);
  }, [context, open, runId]);

  useEffect(() => {
    const browser = browserRef.current as (HTMLDivElement & { inert: boolean }) | null;
    if (browser !== null) browser.inert = narrow && selection !== null;
  }, [narrow, selection]);

  const closeDetail = useCallback((): void => {
    setSelection(null);
    const trigger = detailTriggerRef.current;
    window.setTimeout(() => trigger?.isConnected && trigger.focus({ preventScroll: true }), 0);
  }, []);

  const closeCenter = useCallback((): void => {
    setSelection(null);
    onClose();
    restoreFocus(returnFocus);
  }, [onClose, returnFocus]);

  useEffect(() => {
    if (!open) return;
    const onEscape = (event: KeyboardEvent): void => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      if (selection !== null) closeDetail();
      else closeCenter();
    };
    window.addEventListener("keydown", onEscape);
    return () => window.removeEventListener("keydown", onEscape);
  }, [closeCenter, closeDetail, open, selection]);

  const trapOuterFocus = (event: React.KeyboardEvent<HTMLDivElement>): void => {
    if (event.key !== "Tab" || (narrow && selection !== null)) return;
    const focusable = Array.from(
      dialogRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? [],
    ).filter((item) => !item.closest('[aria-hidden="true"]'));
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus({ preventScroll: true });
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus({ preventScroll: true });
    }
  };

  const selectDetail = (next: AuditSelectionDTO, trigger: HTMLElement): void => {
    detailTriggerRef.current = trigger;
    setSelection(next);
  };

  if (!open) return null;

  const summary = summaryState.summary;
  const unavailable = summary?.availability === "unavailable";

  return (
    <div className="audit-center-backdrop">
      <div
        ref={dialogRef}
        className={`audit-center${technical ? "" : " audit-center--research"}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby="audit-center-title"
        aria-label="审计中心"
        onKeyDown={trapOuterFocus}
      >
        <header className="audit-center-head">
          <div className="audit-center-identity">
            <span className="audit-center-seal" aria-hidden="true">审</span>
            <div>
              <span className="eyebrow">审计中心 · 研究检查</span>
              <h2 id="audit-center-title">审计中心</h2>
              <p className="qr-meta">核对研究能否使用、失败原因和资料限制。</p>
            </div>
          </div>
          <div className="audit-center-runline">
            <strong>{summary?.run.ticker ?? "读取中"}</strong>
            <span>{!summary ? "等待摘要" : summary.run.status === "completed" && research.record?.state === "insight_ready"
              && research.record.record.synthesis === null ? "部分完成" : statusLabel(summary.run.status)}</span>
            {technical ? <span>{summary ? `记录序号 ${summary.source_sequence}` : "—"}</span> : null}
            {summaryState.refreshing ? <span className="audit-refreshing">正在校验…</span> : null}
          </div>
          <div className="audit-center-actions">
            <button type="button" onClick={() => { summaryState.refresh(); research.retry(); }} disabled={summaryState.loading}>
              刷新摘要
            </button>
            <button
              ref={closeRef}
              type="button"
              className="audit-center-close"
              aria-label="关闭审计中心"
              onClick={closeCenter}
            >
              ×
            </button>
          </div>
        </header>

        <div
          ref={browserRef}
          data-testid="audit-browser"
          className="audit-center-browser"
          aria-hidden={narrow && selection !== null ? true : undefined}
        >
          <nav className="audit-center-nav" aria-label="审计分区">
            <span className="audit-nav-label">目录</span>
            <button type="button" className={!technical ? "active" : ""} aria-current={!technical ? "page" : undefined} onClick={() => { setTechnical(false); setSelection(null); }}><span>01</span>研究检查</button>
            <button type="button" className={technical ? "active" : ""} aria-expanded={technical} onClick={() => { setTechnical(value => !value); setSelection(null); setSection("overview"); }}><span>02</span>技术排查</button>
            {technical ? (Object.keys(SECTION_LABELS) as AuditSectionId[]).map((id, index) => {
              const count = summary?.sections.find((item) => item.section_id === id)?.item_count;
              return (
                <button
                  type="button"
                  key={id}
                  className={section === id ? "active" : ""}
                  aria-current={section === id ? "page" : undefined}
                  onClick={() => {
                    setSection(id);
                    setSelection(null);
                  }}
                >
                  <span>{String(index + 1).padStart(2, "0")}</span>
                  {SECTION_LABELS[id]}
                  <em>{count ?? "—"}</em>
                </button>
              );
            }) : null}
            <div className="audit-nav-foot">
              <span>只读 · 本机</span>
              <span>只展示保存记录</span>
            </div>
          </nav>

          <main className="audit-center-summary">
            <header className="audit-summary-head">
              <div>
                <span className="eyebrow">{technical ? "技术排查" : "研究结果与限制"}</span>
                <h3>{technical ? SECTION_LABELS[section] : "研究检查"}</h3>
              </div>
              {summary && technical ? (
                <span className={`audit-availability audit-availability--${summary.availability}`}>
                  {statusLabel(summary.availability)}
                </span>
              ) : null}
            </header>

            {summaryState.loading ? <AuditSummarySkeleton /> : null}
            {unavailable || (summaryState.error !== null && summary === null) ? (
              <div className="audit-summary-state">
                <span aria-hidden="true">!</span>
                <h4>审计摘要当前不可用</h4>
                <p>研究正文保持不变；系统不会自动读取原始内容。</p>
                <button type="button" onClick={summaryState.refresh}>重新读取审计摘要</button>
              </div>
            ) : null}
            {summary !== null && !unavailable ? (
              technical ? <AuditSection
                section={section}
                summary={summary}
                context={context}
                onSelect={selectDetail}
              /> : <AuditResearchOverview summary={summary} process={research.process} response={research.record} loading={research.loading} error={research.error} onRetry={research.retry} />
            ) : null}
          </main>
        </div>

        {selection !== null ? (
          <AuditDetailPanel
            narrow={narrow}
            detail={detailState.detail}
            loading={detailState.loading}
            error={detailState.error}
            onBack={closeDetail}
            onRetry={detailState.retry}
          />
        ) : technical ? (
          <aside className="audit-detail-empty" aria-label="审计详情">
            <span aria-hidden="true">↗</span>
            <h3>选择一项记录</h3>
            <p>摘要不会自动读取 Prompt、配置值或产物内容。</p>
          </aside>
        ) : null}
      </div>
    </div>
  );
}

function AuditSummarySkeleton(): JSX.Element {
  return (
    <div className="audit-summary-skeleton" aria-busy="true" aria-label="正在读取审计摘要">
      <span /><span /><span /><span />
    </div>
  );
}

function AuditSection({
  section,
  summary,
  context,
  onSelect,
}: {
  section: AuditSectionId;
  summary: AuditSummaryDTO;
  context: AuditEntryContext | null;
  onSelect(selection: AuditSelectionDTO, trigger: HTMLElement): void;
}): JSX.Element {
  if (section === "overview") {
    return (
      <div className="audit-overview">
        <button
          type="button"
          className="audit-run-card"
          onClick={(event) => onSelect({ kind: "run", id: "run" }, event.currentTarget)}
        >
          <span className="audit-card-index">运行 · {STATUS_LABELS[summary.run.status] ?? "状态未记录"}</span>
          <strong>{summary.run.ticker}</strong>
          <span>公司研究</span>
        </button>
        <div className="audit-count-grid">
          <Count label="角色" value={summary.counts.roles} />
          <Count label="轮次" value={summary.counts.turns} />
          <Count label="工具" value={summary.counts.tool_calls} />
          <Count label="产物" value={summary.counts.artifacts} />
        </div>
        {summary.counts.native_counts ? <section className="audit-stage-ledger"><h4>原生调用的记录口径</h4><p>主分析预算授权：{countLabel(summary.counts.native_counts.main_budget)}；结构化修复预算授权：{countLabel(summary.counts.native_counts.repair_budget)}</p><p>SDK 主发出授权：{countLabel(summary.counts.native_counts.sdk_main)}；修复：{countLabel(summary.counts.native_counts.sdk_repair)}</p><p>SDK 合计：{countLabel(summary.counts.native_counts.sdk_total)}。授权不证明供应商接收、成功或计费。</p><p>数据能力：{countLabel(summary.counts.native_counts.data_capability)}；HTTP 尝试：{countLabel(summary.counts.native_counts.data_http)}</p><p>产物数量包括过程保存文件，不等于研究成果数量。</p></section> : null}
        <ModelUsageTable usage={summary.counts.model_usage ?? null} />
        <section className="audit-stage-ledger">
          <h4>阶段导航</h4>
          {summary.stage_navigation.map((stage, index) => (
            <article
              key={stage.stage_id}
              data-highlighted={context?.stageId === stage.stage_id ? "true" : undefined}
            >
              <span>{String(index + 1).padStart(2, "0")}</span>
              <div><strong>{ROLE_LABELS_ZH[stage.stage_id] ?? stage.label}</strong><small>{statusLabel(stage.availability)}</small></div>
              <em>{statusLabel(stage.status)}</em>
            </article>
          ))}
        </section>
      </div>
    );
  }
  if (section === "roles") {
    return <AuditList empty="没有记录角色执行事实。">{summary.roles.map((item) => (
      <AuditItemButton
        key={item.item_id}
        title={ROLE_LABELS_ZH[item.actor_id] ?? item.label}
        meta={`${statusLabel(item.status)} · ${item.turn_count === null ? "轮次未记录" : `${item.turn_count} 轮`} · ${item.model_observation ? `SDK 发出授权 ${countLabel(item.model_observation)}` : item.model_call_count === null ? "模型调用未记录" : `${item.model_call_count} 次模型调用`}`}
        highlighted={context?.itemId === item.item_id}
        onClick={(event) => onSelect({ kind: "role", id: item.item_id }, event.currentTarget)}
      />
    ))}</AuditList>;
  }
  if (section === "capabilities") {
    return <AuditList empty="此运行没有记录能力降级。">{summary.capabilities.map((item) => (
      <AuditItemButton
        key={item.item_id}
        title={item.label}
        meta={`${statusLabel(item.status)} · ${item.reason_codes.join("、") || "无原因分类"}`}
        highlighted={context?.itemId === item.item_id}
        onClick={(event) => onSelect({ kind: "capability", id: item.item_id }, event.currentTarget)}
      />
    ))}</AuditList>;
  }
  if (section === "tools") {
    return <AuditList empty="此运行没有记录工具调用。">{summary.tools.map((item) => (
      <AuditItemButton
        key={item.item_id}
        title={item.tool_name}
        meta={`${statusLabel(item.status)} · ${item.execution_count} 次执行 · ${item.cache_status === "not_recorded" ? "缓存状态未记录" : `缓存 ${item.cache_status}`}`}
        highlighted={context?.itemId === item.item_id}
        onClick={(event) => onSelect({ kind: "tool", id: item.item_id }, event.currentTarget)}
      />
    ))}</AuditList>;
  }
  if (section === "artifacts") {
    return <AuditList empty="此运行没有持久化产物。">{summary.artifacts.map((item) => (
      <ArtifactButton key={item.item_id} item={item} onSelect={onSelect} highlighted={context?.itemId === item.item_id} />
    ))}</AuditList>;
  }
  return (
    <div className="audit-prompt-config">
      <AuditSubsection title="Prompt 快照" count={summary.prompts.length}>
        {summary.prompts.map((item) => (
          <AuditItemButton
            key={item.item_id}
            title={item.label}
            meta={`${item.actor_id ?? "未知角色"} · ${REDACTION_LABELS[item.redaction_status] ?? item.redaction_status}`}
            highlighted={context?.itemId === item.item_id}
            onClick={(event) => onSelect({ kind: "prompt", id: item.item_id }, event.currentTarget)}
          />
        ))}
      </AuditSubsection>
      <AuditSubsection title="生效配置" count={summary.configs.length}>
        {summary.configs.map((item) => (
          <AuditItemButton
            key={item.item_id}
            title={item.label}
            meta={`${item.actor_id ?? "运行级"} · ${REDACTION_LABELS[item.redaction_status] ?? item.redaction_status}`}
            highlighted={context?.itemId === item.item_id}
            onClick={(event) => onSelect({ kind: "config", id: item.item_id }, event.currentTarget)}
          />
        ))}
      </AuditSubsection>
    </div>
  );
}

function usageCell(metric: AuditUsageMetricDTO, calls: number, format: (value: number) => string): string {
  if (calls === 0) return "—";
  if (metric.value === null) return "未知";
  const text = format(metric.value);
  return metric.known_attempts < calls ? `至少 ${text}（${metric.known_attempts}/${calls} 次有记录）` : text;
}

const tokens = (value: number) => value.toLocaleString("zh-CN");

function elapsed(ms: number): string {
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} 秒`;
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
}

function ModelUsageTable({ usage }: { usage: AuditModelUsageDTO | null }): JSX.Element {
  const rows = usage ? [...usage.stages, ...(usage.research_total ? [usage.research_total] : []), ...(usage.explanation ? [usage.explanation] : [])] : [];
  return <section className="audit-stage-ledger audit-usage">
    <h4>模型用量（按阶段）</h4>
    {usage?.research_total ? null : <p>此运行未保存研究调用台账，研究阶段用量未记录。</p>}
    {rows.length ? <div className="audit-usage-scroll"><table className="data-table">
      <thead><tr><th>阶段</th><th>调用次数</th><th>输入 Token</th><th>输出 Token</th><th>缓存命中 Token</th><th>调用耗时</th></tr></thead>
      <tbody>{rows.map(row => <tr key={row.stage_id} data-total={row.stage_id === "research_total" ? "true" : undefined}>
        <td>{row.label}</td>
        <td>{row.calls}{row.failed_calls ? `（失败 ${row.failed_calls}）` : ""}</td>
        <td>{usageCell(row.input_tokens, row.calls, tokens)}</td>
        <td>{usageCell(row.output_tokens, row.calls, tokens)}</td>
        <td>{usageCell(row.cached_tokens, row.calls, tokens)}</td>
        <td>{usageCell(row.elapsed_ms, row.calls, elapsed)}</td>
      </tr>)}</tbody>
    </table></div> : null}
    <p>统计已发出的模型调用；供应商未报告的用量显示为“未知”，不按 0 计入。调用耗时为各次调用之和，并行执行时大于实际用时。通俗解读是发布后的独立任务，不计入研究合计。</p>
  </section>;
}

function Count({ label, value }: { label: string; value: number | null }): JSX.Element {
  return <div><strong>{value ?? "未记录"}</strong><span>{label}</span></div>;
}

function AuditList({ children, empty }: { children: React.ReactNode; empty: string }): JSX.Element {
  const items = useMemo(() => Array.isArray(children) ? children : [children], [children]);
  return <div className="audit-item-list">{items.length && items[0] ? items : <p className="placeholder">{empty}</p>}</div>;
}

function AuditItemButton({
  title,
  meta,
  highlighted,
  onClick,
}: {
  title: string;
  meta: string;
  highlighted: boolean;
  onClick: React.MouseEventHandler<HTMLButtonElement>;
}): JSX.Element {
  return (
    <button
      type="button"
      className="audit-item-button"
      data-highlighted={highlighted ? "true" : undefined}
      onClick={onClick}
    >
      <span className="audit-item-rule" aria-hidden="true" />
      <span><strong>{title}</strong><small>{meta}</small></span>
      <em aria-hidden="true">→</em>
    </button>
  );
}

function ArtifactButton({
  item,
  onSelect,
  highlighted,
}: {
  item: AuditArtifactSummaryDTO;
  onSelect(selection: AuditSelectionDTO, trigger: HTMLElement): void;
  highlighted: boolean;
}): JSX.Element {
  return (
    <AuditItemButton
      title={item.is_report ? `已发布报告 · ${item.label}` : item.label}
      meta={`${item.media_type} · ${item.byte_size} B · ${EXPOSURE_LABELS[item.content_exposure] ?? item.content_exposure}`}
      highlighted={highlighted}
      onClick={(event) => onSelect(
        { kind: item.is_report ? "report" : "artifact", id: item.item_id },
        event.currentTarget,
      )}
    />
  );
}

function AuditSubsection({
  title,
  count,
  children,
}: {
  title: string;
  count: number;
  children: React.ReactNode;
}): JSX.Element {
  return (
    <section>
      <header><h4>{title}</h4><span>{count}</span></header>
      {count ? children : <p className="placeholder">历史运行未记录。</p>}
    </section>
  );
}
