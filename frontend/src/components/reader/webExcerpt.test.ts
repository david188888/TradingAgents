import { describe, expect, it } from "vitest";
import { cleanWebExcerpt } from "./webExcerpt";

// Same fixtures as tests/test_search_admission.py; the reader mirrors the current (v3) policy.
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

const PAGE_RESIDUE_V3 = `<!--THE END-->
分享

0
港股 &gt; 正文

行情 股吧 新闻 外汇 新三板

## 沃尔核材减持公告 &amp; 回购进展

2026年11月27日 20:46 智通财经网
微信 腾讯QQ QQ空间
HHLR减持沃尔核材34.6万股，每股作价7.35港元。
点赞 收藏
业务板块 营收 占比 毛利率
电子材料 13.33 33.79% 40.98%
| 名称 | 价格 |
|---|---|
| | |
| 沃尔核材 | 13.88 |
公司称“回购按计划推进”
[Sample Name

Sample Code

 +43.14%](https://www.futunn.com/stock/02211-HK) [Sample Name

Sample Code

 +34.32%](https://www.futunn.com/stock/02685-HK) [4

开拓药业-B

 +31.49%](https://www.futunn.com/stock/09939-HK)
详见[公告
原文](https://www.cninfo.com.cn/a.pdf)。
[流量闸门收紧](https://finance.sina.com.cn/money/bank/2026-10-2
`;
const CLEANED_V3 = "沃尔核材减持公告 & 回购进展\n\n2026年11月27日 20:46 智通财经网\n"
  + "HHLR减持沃尔核材34.6万股，每股作价7.35港元。\n业务板块 营收 占比 毛利率\n电子材料 13.33 33.79% 40.98%\n"
  + "| 名称 | 价格 |\n| 沃尔核材 | 13.88 |\n公司称“回购按计划推进”\n\n详见公告 原文。\n流量闸门收紧";
const FLAT_PAGE = "关于我们 网站声明 联系方式 用户反馈 网站地图 帮助 首页 电报 话题 盯盘 VIP FM 投研 下载 "
  + "2026年10月27日 16:05:19 查看原文 沃尔核材：前三季度净利润同比增长6.77%";

describe("cleanWebExcerpt", () => {
  it("drops plain-text menus and page markup like v3 admission", () => {
    expect(cleanWebExcerpt(PAGE_RESIDUE_V3)).toBe(CLEANED_V3);
    expect(cleanWebExcerpt(FLAT_PAGE)).toBe("2026年10月27日 16:05:19 查看原文 沃尔核材：前三季度净利润同比增长6.77%");
    expect(cleanWebExcerpt("正文内容")).toBe("正文内容");
    const prose = "Shares of the company rose in early trading on strong cable demand from data centers";
    expect(cleanWebExcerpt(prose)).toBe(prose);
    expect(cleanWebExcerpt("日期 | 开盘 | 最高 | 最低 | 收盘\n---|---|---|---|---\n2026-10-23 | 14.21 | 14.87 | 13.91 | 14.81"))
      .toBe("日期 | 开盘 | 最高 | 最低 | 收盘\n2026-10-23 | 14.21 | 14.87 | 13.91 | 14.81");
  });

  it("cleans the quoted body and bare-URL title of a fact statement", () => {
    expect(cleanWebExcerpt(`来源《https://static.cninfo.com.cn/finalpage/2026-05-22/1225327691.PDF》载明：${PAGE_RESIDUE_V3}`))
      .toBe(`来源《static.cninfo.com.cn/…/1225327691.PDF》载明：${CLEANED_V3}`);
    expect(cleanWebExcerpt(`来源《测试公司报告》载明：${CLEANED_V3}`)).toBe(`来源《测试公司报告》载明：${CLEANED_V3}`);
  });


  it("matches the admission-layer cleaning", () => {
    expect(cleanWebExcerpt(PAGE_RESIDUE)).toBe("| 名称 | 价格(元) | 涨跌幅 |\n\n"
      + "公司代码：600519\n测试公司公布年度报告，营业收入 745000000 元。证券之星\n\n"
      + "详见公告原文。");
    expect(cleanWebExcerpt("[首页](https://a.cn/) > [财经](https://a.cn/f) › [正文](https://a.cn/x)\n正文内容")).toBe("正文内容");
    expect(cleanWebExcerpt("[完整的长篇公告标题链接](https://a.cn/x)")).toBe("完整的长篇公告标题链接");
    expect(cleanWebExcerpt(PAGE_RESIDUE_V2)).toBe("2026年08月24日 23:09 智通财经网\n\n"
      + "深圳市沃尔核材公告称拟开展套期保值。\n| 名称 | 价格 |\n\n沃尔核材 -0.91%");
  });
});
