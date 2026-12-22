import { describe, expect, it } from "vitest";
import { cleanWebExcerpt } from "./webExcerpt";

// Same fixture and expectation as tests/test_search_admission.py.
const PAGE_RESIDUE = `![新浪财经](http://i2.sinaimg.cn/dy/images/header/2009/standardl2nav_finance.gif)
[首页](https://finance.sina.com.cn/) > [股票](https://finance.sina.com.cn/stock/) > 正文

### [公司资料](http://vip.stock.finance.sina.com.cn/corp/go.php/vCI_CorpInfo/stockid/002130.phtml)

| 名称 | 价格(元) | [涨跌幅](javascript:void(0)) |
| --- | --- | --- |

公司代码：600519
测试公司公布年度报告，营业收入 745000000 元。[证券之星](javascript:;)

![](//i.sso.sina.com.cn/images/login/icon.png)
详见[公告原文](https://www.cninfo.com.cn/test.pdf)。`;

describe("cleanWebExcerpt", () => {
  it("matches the admission-layer cleaning", () => {
    expect(cleanWebExcerpt(PAGE_RESIDUE)).toBe("| 名称 | 价格(元) | 涨跌幅 |\n| --- | --- | --- |\n\n"
      + "公司代码：600519\n测试公司公布年度报告，营业收入 745000000 元。证券之星\n\n"
      + "详见[公告原文](https://www.cninfo.com.cn/test.pdf)。");
    expect(cleanWebExcerpt("[首页](https://a.cn/) > [财经](https://a.cn/f) › [正文](https://a.cn/x)\n正文内容")).toBe("正文内容");
    expect(cleanWebExcerpt("[完整的长篇公告标题链接](https://a.cn/x)")).toBe("[完整的长篇公告标题链接](https://a.cn/x)");
  });
});
