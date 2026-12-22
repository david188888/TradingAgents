import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import type { InsightReportDTO, NumericAnchorV1DTO, SourceEvidenceV1DTO, ReportExplanationDTO, SavedInsightDTO } from "../../api/contracts";
import { AGENT_LABELS } from "../../domain/readerExplanation";
import { useFieldLabels } from "../../hooks/useFieldLabels";
import { SafeMarkdown } from "../shared/SafeMarkdown";
import { GAP_GROUPS, readerGaps } from "./readerGaps";
import { BASIS, compactAnchors, formatAmount, numericLabel, readableFact, readableMetadata, readableRendered } from "./readerNumbers";
import { isRawFields, readableLocator, sourceLabel, sourceLimitations } from "./readerSources";
import { cleanWebExcerpt } from "./webExcerpt";

const ROLES: Record<string, string> = { operating_quality: AGENT_LABELS.operating_quality, event_context: AGENT_LABELS.event_context,
  market_context: AGENT_LABELS.market_context, focus_response: AGENT_LABELS.focus_response };
const ROLE_ORDER = ["operating_quality", "event_context", "market_context", "focus_response"];
const STATUS = { accepted: "可追溯研究观点", pending: "待验证", excluded: "已撤回或修订" };
const REVIEW = { challenged: "提出质疑", no_counterevidence: "本次审阅范围内未发现有效反证", unreviewed: "尚未审阅", failed: "审阅失败", verified: "决策核验通过" };
const ACTION = { maintain: "维持", revise: "修订", withdraw: "撤回", uncertain: "尚不能回答" };
const STANCE = { favorable: "有利", neutral: "中性", unfavorable: "不利" };

function Source({source}: {source: SourceEvidenceV1DTO}) {
  const content = source.content;
  const raw = content?.text ?? "";
  const fields = content ? isRawFields(content.kind, raw) : false;
  const shown = source.evidence_id.startsWith("web.") ? cleanWebExcerpt(raw) : raw;
  const limits = sourceLimitations(source.limitations);
  return <section className="ir-source">
    <h5 title={source.source_name}>{sourceLabel(source.source_name)}</h5>
    {content ? <><p title={content.locator_label}>定位：{readableLocator(content.locator_label)}</p>
      {fields ? <details><summary>原始数据</summary><pre>{JSON.stringify(JSON.parse(raw), null, 2)}</pre></details> : <><pre>{shown}</pre>
        {shown !== raw ? <details><summary>查看保存原文</summary><pre>{raw}</pre></details> : null}</>}</> : <p>未保存支持片段。</p>}
    {source.public_url && /^https?:\/\//i.test(source.public_url) ? <a href={source.public_url} target="_blank" rel="noreferrer">打开公开来源 ↗</a> : null}
    <p className="qr-meta">资料可用时间：{source.usable_as_of ?? "未记录"}</p>
    {/* Accessible names follow the visible Chinese text; raw codes stay in the tooltip. */}
    {limits.length ? <ul className="ir-source-limits">{limits.map(row => <li key={row.text} aria-label={row.text} title={row.codes.join("\n")}>{row.text}</li>)}</ul> : null}
  </section>;
}

/** Saved evidence opens beside the report so the reading position is kept. */
function EvidenceDrawer({title, subtitle, focus, onClose, children}: {
  title: string; subtitle: string; focus: string | null; onClose: () => void; children: ReactNode;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const dialogRef = useRef<HTMLElement>(null);
  useEffect(() => {
    closeRef.current?.focus({preventScroll: true});
    if (focus) bodyRef.current?.querySelector<HTMLElement>(`[data-ref="${focus}"]`)?.scrollIntoView?.({block: "start"});
  }, [focus]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" || event.key === "Esc") { event.preventDefault(); event.stopPropagation(); onClose(); return; }
      if (event.key !== "Tab" || !dialogRef.current) return;
      // Keep Tab and Shift+Tab cycling inside the open drawer.
      const focusable = [...dialogRef.current.querySelectorAll<HTMLElement>("a[href], button:not([disabled]), summary, [tabindex]:not([tabindex='-1'])")];
      const first = focusable[0], last = focusable[focusable.length - 1];
      const active = document.activeElement;
      const outside = !dialogRef.current.contains(active);
      if (event.shiftKey ? outside || active === first : outside || active === last) {
        event.preventDefault();
        (event.shiftKey ? last : first)?.focus();
      }
    };
    // Window capture runs before any page or dialog handler, wherever focus or the event target is.
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onClose]);
  return createPortal(<div className="ir-drawer-backdrop" onClick={event => { if (event.target === event.currentTarget) onClose(); }}>
    <aside ref={dialogRef} className="ir-drawer" role="dialog" aria-modal="true" aria-labelledby="ir-drawer-title">
      <header><div><h3 id="ir-drawer-title">{title}</h3><p>{subtitle}</p></div>
        <button ref={closeRef} type="button" aria-label="关闭依据" onClick={onClose}>×</button></header>
      <div ref={bodyRef} className="ir-drawer-body">{children}</div>
    </aside>
  </div>, document.body);
}

/** Structured saved fields drive the page; Markdown is only an inert presentation supplement. */
export function InsightReader({record, role, explanation, presentation = "report"}: {
  record: InsightReportDTO; role?: string; explanation?: ReportExplanationDTO | null;
  presentation?: "report" | "artifacts";
}) {
  const sources = new Map(Object.values(record.catalogs).flatMap(catalog => catalog.sources).map(source => [source.evidence_id, source]));
  const numbers = new Map(Object.values(record.catalogs).flatMap(catalog => catalog.numbers).map(number => [number.anchor.anchor_id, number.anchor]));
  const facts = new Map(Object.values(record.catalogs).flatMap(catalog => catalog.evidence).map(evidence => [evidence.fact_id, evidence]));
  const fieldLabels = useFieldLabels();
  const [drawer, setDrawer] = useState<{item: SavedInsightDTO; label: string; focus: string | null} | null>(null);
  const drawerTrigger = useRef<HTMLElement | null>(null);
  const openEvidence = (item: SavedInsightDTO, label: string, focus: string | null, trigger: HTMLElement) => {
    drawerTrigger.current = trigger;
    setDrawer({item, label, focus});
  };
  const closeEvidence = () => {
    setDrawer(null);
    drawerTrigger.current?.focus({preventScroll: true});
  };
  const evidenceBody = (item: SavedInsightDTO, focus: string | null) => <>
    {record.catalogs[item.catalog_id]?.evidence.filter(evidence => item.fact_ids.includes(evidence.fact_id)).map(evidence =>
      <p key={evidence.ref} data-ref={evidence.ref} className={evidence.ref === focus ? "ir-fact is-focus" : "ir-fact"} title={evidence.text}>{evidence.ref}：{readableFact(evidence.text, fieldLabels)}</p>)}
    {item.source_ids.map(id => { const source = sources.get(id); return source ? <Source key={id} source={source}/> : <p key={id}>来源暂不可读。</p>; })}
    {item.numeric_ids.map(id => { const number = numbers.get(id); return number ? <section key={id} data-ref={id} className={id === focus ? "ir-number is-focus" : "ir-number"}><h5 title={number.label}>{numericLabel(number)}</h5>
      <p className="ir-number-value">{formatAmount(number.value, number.unit)}<span>{BASIS[number.basis]}</span></p>
      <p className="qr-meta">{[number.subject, ...readableMetadata(number.metadata)].join(" · ")}</p>
      <details><summary>计算细节</summary><pre>{JSON.stringify({value: number.value, unit: number.unit, metadata: number.metadata, lineage: number.lineage}, null, 2)}</pre></details></section> : null; })}
  </>;
  const evidenceDetails = (item: SavedInsightDTO, label: string) => <div className="ir-evidence">
    <button type="button" className="ir-evidence-open" onClick={event => openEvidence(item, label, null, event.currentTarget)}>{label}（{item.source_ids.length} 项来源）</button>
  </div>;
  const factCitation = (item: SavedInsightDTO, label = "查看保存依据") => (ref: string) => {
    const evidence = record.catalogs[item.catalog_id]?.evidence.find(candidate => candidate.ref === ref);
    if (!evidence || !item.fact_ids.includes(evidence.fact_id)) return null;
    return <button type="button" className="ir-cite" title={readableFact(evidence.text, fieldLabels)} onClick={event => openEvidence(item, label, ref, event.currentTarget)}>[{ref}]</button>;
  };
  const allItems = [...record.insights, ...record.focus_insights];
  // Inline numeric bindings show "value unit" plus a marker; the label and context stay in its title and drawer.
  const anchorOwners = new Map<string, SavedInsightDTO>();
  for (const item of [...(record.synthesis?.insight_ids.map(id => allItems.find(candidate => candidate.insight_id === id)) ?? []), ...allItems,
    ...record.reviews.flatMap(review => review.note ? [review.note] : []), ...record.responses.map(response => response.note)]) {
    for (const id of item?.numeric_ids ?? []) if (item && !anchorOwners.has(id)) anchorOwners.set(id, item);
  }
  const inlineAnchors = [...anchorOwners.keys()].map(id => numbers.get(id)).filter((anchor): anchor is NumericAnchorV1DTO => Boolean(anchor));
  const anchorRefs = new Map(inlineAnchors.map((anchor, index) => [`NUM${index + 1}`, anchor]));
  const anchorTokens = new Map(inlineAnchors.map((anchor, index) => [anchor.anchor_id, `[NUM${index + 1}]`]));
  const scoped = (item?: SavedInsightDTO) => item ? inlineAnchors.filter(anchor => item.numeric_ids.includes(anchor.anchor_id)) : inlineAnchors;
  /** Reader text with compact numbers and `[NUM*]` markers (for Markdown or `linkText`). */
  const reading = (text: string, item?: SavedInsightDTO) => readableRendered(text, value => compactAnchors(value, scoped(item), anchor => anchorTokens.get(anchor.anchor_id) ?? ""));
  /** Plain reader text with compact numbers and no markers (titles, links, drawer headings). */
  const plain = (text: string) => readableRendered(text, value => compactAnchors(value, inlineAnchors));
  const anchorMark = (ref: string, item?: SavedInsightDTO) => {
    const anchor = anchorRefs.get(ref);
    if (!anchor) return null;
    const owner = item && item.numeric_ids.includes(anchor.anchor_id) ? item : anchorOwners.get(anchor.anchor_id);
    const full = [`${numericLabel(anchor)} ${formatAmount(anchor.value, anchor.unit)}（${BASIS[anchor.basis]}）`, anchor.subject, ...readableMetadata(anchor.metadata)].join(" · ");
    return <button type="button" className="ir-num-mark" title={full} aria-label={`查看数值口径：${full}`}
      onClick={event => owner && openEvidence(owner, "查看数值依据", anchor.anchor_id, event.currentTarget)}>ⓘ</button>;
  };
  const citeIn = (item: SavedInsightDTO, label?: string) => (ref: string) => ref.startsWith("NUM") ? anchorMark(ref, item) : factCitation(item, label)(ref);
  // Plain-text fields (claims, review concerns) cannot go through Markdown inside headings.
  const linkFacts = (text: string, item: SavedInsightDTO, label?: string) => reading(text, item).split(/(\[(?:E|NUM)\d+\])/).map((part, index) => {
    const node = /^\[(?:E|NUM)\d+\]$/.test(part) ? citeIn(item, label)(part.slice(1, -1)) : null;
    return node ? <Fragment key={index}>{node}</Fragment> : part;
  });
  const renderCard = (item: SavedInsightDTO) => {
    const reviews = record.reviews.filter(review => review.target_id === item.insight_id);
    const responses = record.responses.filter(response => response.target_id === item.insight_id);
    const entry = explanation?.entries["insight:" + item.insight_id];
    return <article className="ir-insight" key={item.insight_id} id={item.insight_id} data-status={item.status}>
      <div className="ir-insight-meta"><span>{ROLES[item.role] ?? item.role}</span><span>{STATUS[item.status]}</span></div>
      {item.role === "focus_response" ? <p className="ir-focus-question">关注问题：{record.focus_question}</p> : null}
      <h4>{linkFacts(item.rendered.claim, item)}</h4>
      <div className="ir-limit"><strong>反证或局限</strong><SafeMarkdown content={reading(item.rendered.limitations, item)} citations={citeIn(item)}/></div>
      {item.issues.length ? <p className="ir-issue">该观点存在引用、数值或资料缺口，暂不能作为总体判断依据。</p> : null}
      <details className="ir-reasoning"><summary>查看完整推理</summary><SafeMarkdown content={reading(item.rendered.reasoning, item)} citations={citeIn(item)}/>
        {entry ? <aside className="ir-explanation"><h5>通俗解读</h5><SafeMarkdown content={entry.explanation}/><p>{entry.uncertainty}</p></aside> : null}
      </details>
      {reviews.length || responses.length ? <details className="ir-review"><summary>质疑与回应（{reviews.length + responses.length}）</summary>
        {reviews.map((review, index) => <section key={index}><h5>{REVIEW[review.status]}</h5>{review.concern ? <p>{review.note ? linkFacts(review.concern, review.note, "查看质疑依据") : plain(review.concern)}</p> : null}<SafeMarkdown content={review.note ? reading(review.reasoning, review.note) : plain(review.reasoning)} citations={review.note ? citeIn(review.note, "查看质疑依据") : undefined}/>{review.note ? evidenceDetails(review.note, "查看质疑依据") : null}</section>)}
        {responses.map((response, index) => <section key={index}><h5>回应：{ACTION[response.action]}</h5><SafeMarkdown content={reading(response.reasoning, response.note)} citations={citeIn(response.note, "查看回应依据")}/>{evidenceDetails(response.note, "查看回应依据")}{response.replacement_id ? <a href={`#${response.replacement_id}`}>查看修订观点</a> : null}</section>)}
      </details> : null}
      {evidenceDetails(item, "查看保存依据")}
    </article>;
  };
  const items = allItems.filter(item => !role || ["challenge", "jev_verify", "code_checks", "evidence"].includes(role) || item.role === role || item.role === role.replace("response_", ""));
  const renderGroup = (groupRole: string) => {
    const groupItems = items.filter(item => item.role === groupRole);
    if (!groupItems.length) return null;
    const current = groupItems.filter(item => item.status !== "excluded");
    const archived = groupItems.filter(item => item.status === "excluded");
    const accepted = groupItems.filter(item => item.status === "accepted").length;
    return <section className="ir-specialty" key={groupRole} aria-label={`${ROLES[groupRole] ?? groupRole} Insight`}>
      <header className="ir-specialty-head"><div><span className="ir-role-mark">{(ROLES[groupRole] ?? groupRole).slice(0, 1)}</span><h3>{ROLES[groupRole] ?? groupRole}</h3></div><span>{accepted} 条可追溯{current.length > accepted ? ` · ${current.length - accepted} 条待验证` : ""}</span></header>
      <div className="ir-insight-list">{current.length ? current.map(renderCard) : <p className="ir-empty">本专项当前没有可采纳观点。</p>}</div>
      {archived.length ? <details className="ir-archived"><summary>已撤回或修订观点（{archived.length}）</summary><div className="ir-insight-list">{archived.map(renderCard)}</div></details> : null}
    </section>;
  };
  const synthesis = record.synthesis;
  const gapRows = presentation === "report" ? readerGaps(record.gaps, ROLES) : [];
  const synthesisCitation = (ref: string) => ref.startsWith("NUM") ? anchorMark(ref) : insightCitation(ref);
  const insightCitation = (ref: string) => {
    const target = synthesis?.reference_ids[ref];
    const item = target ? allItems.find(candidate => candidate.insight_id === target) : undefined;
    return item ? <a className="ir-cite" href={`#${item.insight_id}`} title={`${plain(item.rendered.claim)}（${item.source_ids.length} 项来源）`}>[{ref}]</a> : null;
  };
  const longReasoning = synthesis ? synthesis.reasoning.length > 1000 : false;
  const referencedInsights = synthesis?.insight_ids.map(id => record.insights.find(item => item.insight_id === id)).filter(Boolean) ?? [];
  return <article className={`qr-reader ir-${presentation}`} aria-label={presentation === "artifacts" ? `${ROLES[role ?? ""] ?? "专项"}阶段产物` : "Insight 研究报告"}>
    {presentation === "report" && (!role || role === "synthesis") ? <section className="ir-report" aria-label="综合报告">
      {synthesis ? <>
        <header className={`ir-report-hero ir-stance-${synthesis.stance ?? "none"}`}>
          <div className="ir-report-label"><span>综合判断</span><strong className="ir-stance">{synthesis.stance === null ? "暂不评级" : STANCE[synthesis.stance]}</strong></div>
          <SafeMarkdown content={reading(synthesis.judgement)} className="ir-judgement" citations={synthesisCitation}/>
          <footer><span>基于 {synthesis.insight_ids.length} 条可追溯 Insight · 资料截至 {record.analysis_date}</span>
            {synthesis.dropped_refs?.length ? <span className="ir-dropped-refs" title={synthesis.dropped_refs.join("、")}>综合中有 {synthesis.dropped_refs.length} 个无效引用编号已移除</span> : null}</footer>
        </header>
        <nav className="ir-report-nav" aria-label="综合报告导航"><a href="#ir-reasoning">综合论证</a><a href="#ir-boundaries">研究边界</a><a href="#ir-specialists">专项 Insight</a></nav>
        <section className="ir-reasoning-section" id="ir-reasoning"><h3>判断依据</h3>
          <details className="ir-longform" open={!longReasoning} data-longform><summary>{longReasoning ? "展开完整综合论证" : "综合论证"}{longReasoning ? <span>内容较长，默认收起</span> : null}</summary><SafeMarkdown content={reading(synthesis.reasoning)} citations={synthesisCitation}/></details>
          {referencedInsights.length ? <div className="ir-reference-list"><h4>本判断引用的观点</h4>{referencedInsights.map((item, index) => <a key={item!.insight_id} href={`#${item!.insight_id}`}><span>{String(index + 1).padStart(2, "0")}</span>{plain(item!.rendered.claim)}</a>)}</div> : null}
        </section>
        <div className="ir-boundaries" id="ir-boundaries"><section><h3>研究限制</h3><SafeMarkdown content={reading(synthesis.limitations)} citations={synthesisCitation}/></section><section><h3>后续核查</h3><SafeMarkdown content={reading(synthesis.next_check)} citations={synthesisCitation}/></section></div>
      </> : <section className="ir-no-synthesis"><h3>暂未形成总体判断</h3><p>以下保留已保存的专项研究，不设置默认评级。</p></section>}
    </section> : null}
    {presentation === "report" && gapRows.length ? <section className="ir-gaps" aria-label="资料与流程限制"><h3>资料与流程限制</h3>
      {GAP_GROUPS.map(([group, label]) => {
        const rows = gapRows.filter(row => row.group === group);
        if (!rows.length) return null;
        const list = <ul>{rows.map(row => <li key={row.text} aria-label={row.text} title={row.codes.join("\n")}>{row.urls.length ? <details><summary>{row.text}</summary><ul className="ir-gap-urls">{row.urls.map(url => <li key={url}>{/^https?:\/\//i.test(url) ? <a href={url} target="_blank" rel="noreferrer">{url}</a> : url}</li>)}</ul></details> : row.text}</li>)}</ul>;
        return group === "technical"
          ? <details key={group} className="ir-gap-group"><summary>{label}（{rows.length}）</summary>{list}</details>
          : <div key={group} className="ir-gap-group"><h4>{label}</h4>{list}</div>;
      })}
    </section> : null}
    {presentation === "report" && record.company_basics && (!role || role === "evidence") ? <details className="ir-company"><summary><span>公司基础资料</span><strong>{record.company_basics.company_name}</strong></summary>
      {[...record.company_basics.introduction, ...record.company_basics.fundamentals, ...record.company_basics.quantitative].map(field => <details key={field.claim_id}><summary>{field.label}</summary><p title={facts.get(field.claim_id)?.text}>{readableFact(facts.get(field.claim_id)?.text ?? "", fieldLabels)}</p>{facts.get(field.claim_id)?.source_ids.map(id => { const source = sources.get(id); return source ? <Source key={id} source={source}/> : null; })}</details>)}
    </details> : null}
    <section className="ir-specialties" id={presentation === "report" ? "ir-specialists" : undefined}>
      {presentation === "report" ? <header className="ir-section-heading"><h2>专项 Insight</h2><p>有效观点优先；已撤回或修订版本单独收拢，不与报告依据混杂。</p></header> : null}
      {!items.length ? <p className="ir-empty">尚未形成可读研究观点，请查看资料和执行记录。</p> : null}
      {ROLE_ORDER.map(renderGroup)}
    </section>
    {drawer ? <EvidenceDrawer title={drawer.label} subtitle={plain(drawer.item.rendered.claim)} focus={drawer.focus} onClose={closeEvidence}>{evidenceBody(drawer.item, drawer.focus)}</EvidenceDrawer> : null}
  </article>;
}
