# Documentation

Status: Current

Read only what your task needs:

| Purpose | Core page |
| --- | --- |
| Understand the product and start it | [README](../README.md) · [English](../README.en.md) |
| Understand current goals, workflow, module ownership and extension boundaries | [Architecture](../ARCHITECTURE.md) |
| Create/read research, configure models and recover a run | [Web operations](operations/evidence-research.md) |
| Develop and validate a change | [Contributing](../CONTRIBUTING.md) |

## Optional references

- [Research contract](contracts/research-record.md): evidence/numeric boundaries, V9 search budgets, publication and Reader; [canonical source map](contracts/README.md).
- [Data capabilities](operations/a-share-data-capabilities.md): native source routing, qualification and supplemental-source limits.
- [Wind integration](integrations/wind.md): optional Wind AIFin Market risk metrics, local CLI setup and configuration.
- [ChatGPT accounts](operations/chatgpt-subscription.md): sign-in, catalog, failure handling and credential ownership.
- [Observability and replay](operations/observability-replay.md): safe diagnostics, event recovery and saved-run replay.
- [CLI research](operations/cli-research.md): terminal configuration, preflight, non-interactive JSONL, Markdown export and V9 resume.
- [Course study](../experiments/course_study/README.md): the frozen-input A/B/C review-policy experiment and its offline evaluation; research code outside the product workflow.
- [Frozen-input product replay](../experiments/replay/README.md): replay a saved parent from its initial Insights or its evidence under named product variants and compare usage, L0 checks and Insights offline.
- [Decisions API guide](openrouter-decisions-agent-guide.md): OpenRouter Decisions API request and response shapes for Decider Flash and Jev.

Coding Agents use [AGENTS.md](../AGENTS.md) and its scoped guides. Machine contracts live in code;
Markdown explains purpose, ownership and important limits. A passing link check is not semantic proof.

## History and maintenance

Dated acceptance and diagnosis records live under [reviews](reviews/); treat them as evidence for their
run date, not current guarantees.

[Archive](archive/README.md) retains historical plans, designs and verification records at their existing
paths. They describe their writing-time state, not current behavior or new authorization. Some older
current-document URLs now point to their maintained owner instead of repeating the same explanation.

Mark maintained explanations `Status: Current`. Historical material should identify its date/status,
link the current owner and state: **Do not use this document as evidence of current implementation behavior.**
Use the existing archive status labels, including verification/release records, consistently; do not
silently reinterpret old statements as today's test results. New routine changes need no separate
process narrative. Preserve only decisions or evidence that a future maintainer needs.

<!-- Compatibility anchors for existing section links. -->
<a id="architecture"></a>
<a id="archive"></a>
<a id="contracts"></a>
<a id="current-state"></a>
<a id="decisions"></a>
<a id="document-conventions"></a>
<a id="documentation-index"></a>
<a id="integrations"></a>
<a id="operations"></a>
<a id="reading-rule"></a>
