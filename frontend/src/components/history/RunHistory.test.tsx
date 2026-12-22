/**
 * F3 - RunHistory component tests.
 *
 * RunHistory is now a pure renderer receiving runs/loading/error as props
 * (the fetch lives in WorkbenchLayout via useRunHistory). Verifies: render
 * of a 3-run fixture (completed/failed/running), click -> selectRun wiring,
 * empty-list placeholder, loading placeholder, and error display.
 */
import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import type { RunSummaryDTO } from "../../api/contracts";

const mockStore = vi.hoisted(() => ({
  useWorkbenchSelection: vi.fn(),
}));

vi.mock("../../state/WorkbenchStore", () => ({
  useWorkbenchSelection: mockStore.useWorkbenchSelection,
}));

import { RunHistory } from "./RunHistory";

const FIXTURES: RunSummaryDTO[] = [
  {
    run_id: "run-1",
    status: "completed",
    ticker: "600519.SS",
    analysis_date: "2026-07-18",
    asset_type: "stock",
    created_at: "2026-07-18T10:00:00Z",
    updated_at: "2026-07-18T10:30:00Z",
    latest_sequence: 42,
    final_signal: "Buy",
    summary: "Bullish",
  },
  {
    run_id: "run-2",
    status: "failed",
    ticker: "000001.SZ",
    analysis_date: "2026-07-18",
    asset_type: "stock",
    created_at: "2026-07-18T09:00:00Z",
    updated_at: "2026-07-18T09:15:00Z",
    latest_sequence: 10,
    final_signal: null,
    summary: null,
    error_category: "provider_timeout",
  },
  {
    run_id: "run-3",
    status: "running",
    ticker: "AAPL",
    analysis_date: "2026-07-19",
    asset_type: "stock",
    created_at: "2026-07-19T08:00:00Z",
    updated_at: "2026-07-19T08:05:00Z",
    latest_sequence: 5,
    final_signal: null,
    summary: null,
  },
];

function makeStore(
  overrides: Partial<{
    run_id: string | null;
    selectRun: ReturnType<typeof vi.fn>;
  }> = {},
) {
  return {
    run_id: null as string | null,
    selectRun: vi.fn(),
    stream: {
      state: null,
      status: "idle" as const,
      error: null,
    },
    ...overrides,
  };
}

describe("RunHistory", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockStore.useWorkbenchSelection.mockReturnValue(makeStore());
  });

  it("renders runs from props (newest-first as provided)", () => {
    render(<RunHistory runs={FIXTURES} loading={false} error={null} onDeleteRun={vi.fn()} onClearHistory={vi.fn()} />);

    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(3);

    expect(screen.getByText("600519.SS")).toBeInTheDocument();
    expect(screen.getByText("000001.SZ")).toBeInTheDocument();
    expect(screen.getByText("AAPL")).toBeInTheDocument();

    expect(screen.getByText("已完成", { selector: ".history-group-title" })).toBeInTheDocument();
    expect(screen.getByText(/失败（最近/)).toBeInTheDocument();
    expect(screen.getByText("进行中", { selector: ".history-group-title" })).toBeInTheDocument();
    // The running item still carries the pulsing status badge.
    expect(screen.getByText(/● 运行中/)).toBeInTheDocument();
  });

  it("does not list a completed run without an overall judgement as completed", () => {
    const partial: RunSummaryDTO = { ...FIXTURES[0], run_id: "run-partial", ticker: "002130.SZ", synthesis_available: false };
    render(<RunHistory runs={[partial]} loading={false} error={null} onDeleteRun={vi.fn()} onClearHistory={vi.fn()} />);

    expect(screen.getByText("部分完成", { selector: ".history-group-title" })).toBeInTheDocument();
    expect(screen.getByText("部分完成", { selector: ".status-badge" })).toBeInTheDocument();
    expect(screen.getByText(/未形成总体判断/)).toBeInTheDocument();
    expect(screen.queryByText("已完成")).toBeNull();
  });

  it("groups runs into active / completed / failed sections", () => {
    render(<RunHistory runs={FIXTURES} loading={false} error={null} onDeleteRun={vi.fn()} onClearHistory={vi.fn()} />);

    expect(screen.getByText("进行中", { selector: ".history-group-title" })).toBeInTheDocument();
    expect(screen.getByText("已完成", { selector: ".history-group-title" })).toBeInTheDocument();
    expect(screen.getByText(/失败（最近/)).toBeInTheDocument();

    // Failed item shows the mapped error category instead of a final signal.
    expect(screen.getByText(/供应商超时/)).toBeInTheDocument();
    // All three fixtures still rendered.
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
  });

  it("exposes separate accessible open and delete buttons", () => {
    const store = makeStore();
    mockStore.useWorkbenchSelection.mockReturnValue(store);
    const onOpenRun = vi.fn();
    const onDeleteRun = vi.fn();
    render(<RunHistory runs={FIXTURES} loading={false} error={null} onDeleteRun={onDeleteRun} onClearHistory={vi.fn()} onOpenRun={onOpenRun} />);
    const open = screen.getByRole("button", { name: "打开 AAPL 的研究记录" });
    const remove = screen.getByRole("button", { name: "删除 AAPL 的运行记录" });
    expect(open.tagName).toBe("BUTTON");
    expect(open.contains(remove)).toBe(false);
    fireEvent.click(open);
    expect(store.selectRun).toHaveBeenCalledWith("run-3");
    expect(onOpenRun).toHaveBeenCalledWith("run-3");
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    fireEvent.click(remove);
    expect(confirm).toHaveBeenCalled();
    expect(onDeleteRun).not.toHaveBeenCalled();
    expect(store.selectRun).toHaveBeenCalledTimes(1);
    confirm.mockRestore();
  });

  it("renders only the 3 most recent failed runs", () => {
    const manyFailed: RunSummaryDTO[] = Array.from({ length: 5 }, (_, index) => ({
      run_id: `fail-${index}`,
      status: "failed",
      ticker: `F${index}`,
      analysis_date: "2026-07-18",
      asset_type: "stock",
      // index 0 is newest; order is preserved as supplied
      created_at: `2026-07-18T0${5 - index}:00:00Z`,
      updated_at: `2026-07-18T0${5 - index}:00:00Z`,
      latest_sequence: 1,
      final_signal: null,
      summary: null,
      error_category: "unexpected_internal_failure",
    }));

    render(<RunHistory runs={manyFailed} loading={false} error={null} onDeleteRun={vi.fn()} onClearHistory={vi.fn()} />);

    expect(screen.getAllByRole("listitem")).toHaveLength(3);
    // Items preserve supplied order (newest first per backend contract).
    expect(screen.getByText("F0")).toBeInTheDocument();
    expect(screen.queryByText("F3")).not.toBeInTheDocument();
    expect(screen.getByText(/更早的失败记录已折叠/)).toBeInTheDocument();
  });

  it("calls selectRun with the run_id when an item is clicked", () => {
    const selectRun = vi.fn();
    mockStore.useWorkbenchSelection.mockReturnValue(makeStore({ selectRun }));

    render(<RunHistory runs={FIXTURES} loading={false} error={null} onDeleteRun={vi.fn()} onClearHistory={vi.fn()} />);

    // Click the completed-run item (identified by ticker), since active runs
    // are grouped first and list order is no longer the fixture order.
    fireEvent.click(screen.getByRole("button", { name: "打开 600519.SS 的研究记录" }));
    expect(selectRun).toHaveBeenCalledWith("run-1");
  });

  it("renders the placeholder when there are no runs", () => {
    render(<RunHistory runs={[]} loading={false} error={null} onDeleteRun={vi.fn()} onClearHistory={vi.fn()} />);
    expect(screen.getByText("暂无运行记录")).toBeInTheDocument();
    expect(screen.queryAllByRole("listitem")).toHaveLength(0);
  });

  it("renders the loading placeholder while loading with no runs yet", () => {
    render(<RunHistory runs={[]} loading={true} error={null} onDeleteRun={vi.fn()} onClearHistory={vi.fn()} />);
    expect(screen.getByText("加载中…")).toBeInTheDocument();
  });

  it("renders the error message when fetch failed", () => {
    render(
      <RunHistory
        runs={[]}
        loading={false}
        error={new Error("network down")}
        onDeleteRun={vi.fn()}
        onClearHistory={vi.fn()}
      />,
    );
    expect(screen.getByText(/加载失败/)).toBeInTheDocument();
    expect(screen.getByText(/network down/)).toBeInTheDocument();
  });

  it("calls onDeleteRun after confirming a delete button", () => {
    const onDeleteRun = vi.fn();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    render(
      <RunHistory runs={FIXTURES} loading={false} error={null} onDeleteRun={onDeleteRun} onClearHistory={vi.fn()} />,
    );

    fireEvent.click(screen.getByRole("button", { name: "删除 600519.SS 的运行记录" }));

    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(onDeleteRun).toHaveBeenCalledWith("run-1");
    confirmSpy.mockRestore();
  });

  it("does not call onDeleteRun when deletion is cancelled", () => {
    const onDeleteRun = vi.fn();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(
      <RunHistory runs={FIXTURES} loading={false} error={null} onDeleteRun={onDeleteRun} onClearHistory={vi.fn()} />,
    );

    fireEvent.click(screen.getByRole("button", { name: "删除 600519.SS 的运行记录" }));

    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(onDeleteRun).not.toHaveBeenCalled();
    confirmSpy.mockRestore();
  });

  it("renders a clear-history button only when runs exist", () => {
    const { unmount } = render(
      <RunHistory runs={FIXTURES} loading={false} error={null} onDeleteRun={vi.fn()} onClearHistory={vi.fn()} />,
    );
    expect(screen.getByRole("button", { name: "清空历史" })).toBeInTheDocument();

    unmount();
    render(
      <RunHistory runs={[]} loading={false} error={null} onDeleteRun={vi.fn()} onClearHistory={vi.fn()} />,
    );
    expect(screen.queryByRole("button", { name: "清空历史" })).not.toBeInTheDocument();
  });

  it("calls onClearHistory after the user confirms", () => {
    const onClearHistory = vi.fn();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    render(
      <RunHistory runs={FIXTURES} loading={false} error={null} onDeleteRun={vi.fn()} onClearHistory={onClearHistory} />,
    );

    fireEvent.click(screen.getByRole("button", { name: "清空历史" }));

    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(onClearHistory).toHaveBeenCalledTimes(1);
    confirmSpy.mockRestore();
  });

  it("does not call onClearHistory when the clear is cancelled", () => {
    const onClearHistory = vi.fn();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(
      <RunHistory runs={FIXTURES} loading={false} error={null} onDeleteRun={vi.fn()} onClearHistory={onClearHistory} />,
    );

    fireEvent.click(screen.getByRole("button", { name: "清空历史" }));

    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(onClearHistory).not.toHaveBeenCalled();
    confirmSpy.mockRestore();
  });

  it("disables the clear button while a clear is in flight", () => {
    render(
      <RunHistory
        runs={FIXTURES}
        loading={false}
        error={null}
        onDeleteRun={vi.fn()}
        onClearHistory={vi.fn()}
        clearing
      />,
    );
    expect(screen.getByRole("button", { name: "清空中…" })).toBeDisabled();
  });
  it("offers cursor navigation and disables duplicate loads while a page is pending", () => {
    const loadMore = vi.fn();
    const props = { runs: FIXTURES, loading: false, error: null, onDeleteRun: vi.fn(), onClearHistory: vi.fn(), hasMore: true, onLoadMore: loadMore };
    const { rerender } = render(<RunHistory {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "加载更多历史记录" }));
    expect(loadMore).toHaveBeenCalledTimes(1);
    rerender(<RunHistory {...props} loadingMore />);
    expect(screen.getByRole("button", { name: "加载更多历史记录" })).toBeDisabled();
    rerender(<RunHistory {...props} hasMore={false} />);
    expect(screen.queryByRole("button", { name: "加载更多历史记录" })).not.toBeInTheDocument();
  });

  it("keeps loaded records readable after a later page fails", () => {
    render(<RunHistory runs={FIXTURES} loading={false} error={new Error("offline")} onDeleteRun={vi.fn()} onClearHistory={vi.fn()} hasMore onLoadMore={vi.fn()} />);
    expect(screen.getByText(/offline/)).toBeVisible();
    expect(screen.getByRole("button", { name: "打开 AAPL 的研究记录" })).toBeVisible();
    expect(screen.getByRole("button", { name: "加载更多历史记录" })).toBeEnabled();
  });

  it("makes older failures reachable after expanding the initial cap", () => {
    const failed = Array.from({ length: 5 }, (_, index) => ({ ...FIXTURES[1], run_id: `older_failure_${index}`, ticker: `Failed${index}` }));
    render(<RunHistory runs={failed} loading={false} error={null} onDeleteRun={vi.fn()} onClearHistory={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "打开 Failed4 的研究记录" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "显示更早的失败记录" }));
    expect(screen.getByRole("button", { name: "打开 Failed4 的研究记录" })).toBeVisible();
  });

});
