# A/B Matrix Preflight Implementation Plan

> Status: Historical (2026-11-25). Paths below predate the 2026-12-18 move: runners now live in
> `experiments/course_study/runners/` and the manifest in `experiments/course_study/manifest.draft.json`.
> Current entry: [course study](../README.md). **Do not use this document as evidence of current implementation behavior.**

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Verify the formal A/B matrix and archived market evidence offline before implementing any dispatch.

**Architecture:** `scripts/run_experiment_matrix.py` validates an explicitly draft manifest and prints logical tasks (not native run IDs). A/B depend on one freeze per ticker and repeat. Cost reservations are optional scenario inputs; absent, partial or over-budget inputs cannot be mistaken for a passed budget. `market-preflight` reads committed checkpoints, separately reporting source admission and whether the market role received evidence. Neither command schedules or calls suppliers.

**Tech Stack:** Python, existing `RunStore`/`load_checkpoint`, pytest and Ruff.

---

### Task 1: Add the A/B planning boundary

- Create `experiments/manifest.draft.json` from §4.1: eight held-out companies, seeds `[1, 2]`, A/B settings, and 120/8 CNY guard. Leave the cutoff and cost reservations unset. Do not promote this as a locked full experiment manifest.
- Implement `plan-ab --manifest`: validate the design, produce 16 freeze + 32 child tasks, count one upstream reservation per repeat, and distinguish budget `unknown`, `within_scenario` and `over_limit`. Do not accept a live execution option. Do not change production defaults or existing worktree edits.
- Add `tests/test_experiment_matrix_preflight.py`: cover dependencies, explicit unknown cost, aggregate/single ceilings, invalid design and invalid dates. Run with the local `.venv` from this worktree.

### Task 2: Read frozen market coverage

- Add `market-preflight --run-store ... --run-id ...`: use the existing committed checkpoint reader and display the admissions for price history, valuation and peers plus market catalog coverage. Missing admission is `not_recorded`, never inferred from a prior archive. A qualified source or a nonempty catalog alone is not sufficient. Report why the archived sample is blocked without fetching replacements.
- Cover a rejected/absent admission, empty catalog and a passing fixture. Run the original archive and the imported freeze. Record vendor-specific reasons, not a new live result.

### Task 3: Validate and record

- Run targeted offline pytest, Ruff and `git diff --check`. Store JSON readbacks and results under the workspace experiment archive, not under `experiments/` in the code checkout. No commit, push, cutoff selection, model authority or data fetch in this work batch.

### Follow-on: A/B execution rehearsal

- Add `scripts/ab_matrix_runner.py` as an internal adapter with explicit runner injection and **no live invocation path**. Use `RunStore`, the native freeze/fork/publication contracts, and a batch-owned registry. Allocate the native run ID before execution; tie it to task, cutoff and canonical request identity. Store status, outcome and elapsed time before moving to a dependent task. Validate parent lineage and saved outputs on re-entry.
- In `tests/test_ab_matrix_runner.py`, run the real native runner against local source/model fixtures; interrupt once with a saved checkpoint; verify the same run ID resumes, a finished A is not re-run, A/B share the frozen input, and the parent archive and the logical bindings are preserved. Check that a recorded failure does not silently retry.
- Keep live dispatch disabled until the formal date/config and monetary limits are acknowledged, and durable per-attempt budget reservation and market evidence checks are wired before model dispatch.
