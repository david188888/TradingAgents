import { describe, expect, it } from "vitest";
import { readerGaps } from "./readerGaps";

describe("readerGaps segment codes", () => {
  it("labels operating segment gaps in Chinese", () => {
    const rows = readerGaps([
      "global_coverage:operating_detail:partial",
      "global_gap:operating_detail:operating_gross_profit_contribution_unavailable:product",
      "global_gap:operating_detail:operating_classification_total_not_covered:region",
      "global_gap:operating_detail:operating_table_unqualified:profitability",
      "global_gap:operating_detail:operating_table_layout_not_admitted",
    ], {});
    const text = rows.map(row => row.text).join("\n");
    expect(text).toContain("分产品数据未覆盖全部营业收入，未计算毛利润贡献占比");
    expect(text).toContain("分地区收入合计与营业收入不一致");
    expect(text).toContain("收入、成本与毛利率表未通过核对");
    expect(text).toContain("分业务收入与毛利表未能可靠解析");
    expect(text).not.toContain("其他资料缺口");
  });
});
