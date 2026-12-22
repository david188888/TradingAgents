import { describe, expect, it } from "vitest";
import { cleanWebExcerpt } from "./webExcerpt";

// Same fixtures as tests/test_search_admission.py; the reader mirrors the current (v2) policy.
const PAGE_RESIDUE = `![新浪财经](http://i2.sinaimg.cn/dy/images/header/2009/standardl2nav_finance.gif)
[首页](https://finance.sina.com.cn/) > [股票](https://finance.sina.com.cn/stock/) > 正文

### [公司资料](http://vip.stock.finance.sina.com.cn/corp/go.php/vCI_CorpInfo/stockid/002130.phtml)

| 名称 | 价格(元) | [涨跌幅](javascript:void(0)) |
| --- | --- | --- |

公司代码：600519
测试公司公布年度报告，营业收入 745000000 元。[证券之星](javascript:;)

![](//i.sso.sina.com.cn/images/login/icon.png)
详见[公告原文](https://www.cninfo.com.cn/test.pdf)。`;

const PAGE_RESIDUE_V2 = `2026年08月24日 23:09 [智通财经网](https://www.zhitongcaijing.com/content/detail/1.html)
[新浪财经APP](https://finance.sina.com.cn/mobile/a.shtml?source=x "语音播报") 缩小字体 放大字体 收藏 微博 分享 [MD](https://finance.sina.com.cn/b.shtml.md "复制MD")
## [新浪财经](https://finance.sina.cn/?vt=4 "新浪财经")
深圳市[沃尔核材](https://finance.sina.com.cn/realstock/company/sz002130/nc.shtml)公告称拟开展套期保值。
| [名称](https://a.cn/n) | [价格](https://a.cn/p) |
![新浪财经公众号](//n.sinaimg.cn/finance/a.png "新浪财经公众号")
[沃尔核材 -0.91%](https://www.futunn.com/stock/002130-SZ)`;

describe("cleanWebExcerpt", () => {
  it("matches the admission-layer cleaning", () => {
    expect(cleanWebExcerpt(PAGE_RESIDUE)).toBe("| 名称 | 价格(元) | 涨跌幅 |\n| --- | --- | --- |\n\n"
      + "公司代码：600519\n测试公司公布年度报告，营业收入 745000000 元。证券之星\n\n"
      + "详见公告原文。");
    expect(cleanWebExcerpt("[首页](https://a.cn/) > [财经](https://a.cn/f) › [正文](https://a.cn/x)\n正文内容")).toBe("正文内容");
    expect(cleanWebExcerpt("[完整的长篇公告标题链接](https://a.cn/x)")).toBe("完整的长篇公告标题链接");
    expect(cleanWebExcerpt(PAGE_RESIDUE_V2)).toBe("2026年08月24日 23:09 智通财经网\n\n"
      + "深圳市沃尔核材公告称拟开展套期保值。\n| 名称 | 价格 |\n\n沃尔核材 -0.91%");
  });
});
