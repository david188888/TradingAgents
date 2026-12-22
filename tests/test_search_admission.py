"""Original material and publication time are required for admitted observations."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from tests.search_fixtures import make_search_request
from tradingagents.agents.schemas._search import SearchBatchV1, SearchHitV1
from tradingagents.research.native_versions import WEB_EXCERPT_POLICY, WEB_EXCERPT_POLICY_V1
from tradingagents.research.search_admission import admit_search_batch, clean_web_excerpt


def material(body='公司代码：600519\n测试公司公布年度报告。', **changes):
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    published = datetime.combine(today-timedelta(days=1), datetime.min.time(), timezone.utc)
    hit = SearchHitV1(provider='deepseek', url='https://www.cninfo.com.cn/test',
        canonical_url='https://www.cninfo.com.cn/test', title='测试公司报告',
        content=body, published_at=published, **changes)
    request = make_search_request(cutoff=today, query='测试公司 报告', role='operating_quality')
    return SearchBatchV1(batch_id='batch', input_snapshot_id='v0', requests=(request,), hits=(hit,))


def test_provider_summary_has_no_original_quote():
    batch = material('', summary='只有摘要')
    admitted = admit_search_batch(batch, ticker='600519.SH', cutoff=batch.requests[0].cutoff)
    assert not admitted.observations and admitted.rejections


def test_date_unknown_not_today():
    batch = material()
    batch = batch.model_copy(update={'hits': (batch.hits[0].model_copy(update={'published_at': None}),)})
    assert not admit_search_batch(batch, ticker='600519.SH', cutoff=batch.requests[0].cutoff).observations


def test_original_observation_retains_source_and_scope():
    batch = material()
    admitted = admit_search_batch(batch, ticker='600519.SH', cutoff=batch.requests[0].cutoff)
    assert admitted.observations
    source = admitted.observations[0].source
    assert source.content.text == batch.hits[0].content
    assert source.source_name.startswith('web.') and source.public_url
    assert 'source_reported_not_independently_verified' in source.limitations


def test_historical_page_vintage_unverified():
    batch = material()
    past = batch.requests[0].cutoff-timedelta(days=5)
    assert not admit_search_batch(batch, ticker='600519.SH', cutoff=past).observations


# Residue shapes seen in saved Sina/Futu page bodies.
PAGE_RESIDUE = '''![新浪财经](http://i2.sinaimg.cn/dy/images/header/2009/standardl2nav_finance.gif)
[首页](https://finance.sina.com.cn/) > [股票](https://finance.sina.com.cn/stock/) > 正文

### [公司资料](http://vip.stock.finance.sina.com.cn/corp/go.php/vCI_CorpInfo/stockid/002130.phtml)

| 名称 | 价格(元) | [涨跌幅](javascript:void(0)) |
| --- | --- | --- |

公司代码：600519
测试公司公布年度报告，营业收入 745000000 元。[证券之星](javascript:;)

![](//i.sso.sina.com.cn/images/login/icon.png)
详见[公告原文](https://www.cninfo.com.cn/test.pdf)。'''


def test_v1_web_excerpt_cleaning_removes_page_residue_and_keeps_locator():
    batch = material(PAGE_RESIDUE)
    raw = admit_search_batch(batch, ticker='600519.SH', cutoff=batch.requests[0].cutoff)
    assert raw.observations[0].source.content.text == PAGE_RESIDUE
    assert 'web_residue_removed' not in raw.observations[0].source.limitations
    admitted = admit_search_batch(batch, ticker='600519.SH', cutoff=batch.requests[0].cutoff,
                                  excerpt_policy=WEB_EXCERPT_POLICY_V1)
    source = admitted.observations[0].source
    text = source.content.text
    assert text == ('| 名称 | 价格(元) | 涨跌幅 |\n| --- | --- | --- |\n\n'
                    '公司代码：600519\n测试公司公布年度报告，营业收入 745000000 元。证券之星\n\n'
                    '详见[公告原文](https://www.cninfo.com.cn/test.pdf)。')
    assert source.public_url == batch.hits[0].url and source.content.locator_label == '网页原文起始片段'
    assert 'web_residue_removed' in source.limitations
    clean = admit_search_batch(material(), ticker='600519.SH', cutoff=batch.requests[0].cutoff,
                               excerpt_policy=WEB_EXCERPT_POLICY_V1)
    assert 'web_residue_removed' not in clean.observations[0].source.limitations
    assert text in admitted.observations[0].fact.statement


def test_web_excerpt_cleaning_drops_crumb_only_lines():
    crumbs = '[首页](https://a.cn/) > [财经](https://a.cn/f) › [正文](https://a.cn/x)\n正文内容'
    assert clean_web_excerpt(crumbs, WEB_EXCERPT_POLICY_V1) == clean_web_excerpt(crumbs) == '正文内容'
    assert clean_web_excerpt('[完整的长篇公告标题链接](https://a.cn/x)', WEB_EXCERPT_POLICY_V1) == '[完整的长篇公告标题链接](https://a.cn/x)'
    assert clean_web_excerpt('[完整的长篇公告标题链接](https://a.cn/x)') == '完整的长篇公告标题链接'


# Residue shapes seen in saved Sina/Futu/Sohu fact statements under v1; the reader test shares it.
PAGE_RESIDUE_V2 = '''2026年08月24日 23:09 [智通财经网](https://www.zhitongcaijing.com/content/detail/1.html)
[新浪财经APP](https://finance.sina.com.cn/mobile/a.shtml?source=x "语音播报") 缩小字体 放大字体 收藏 微博 分享 [MD](https://finance.sina.com.cn/b.shtml.md "复制MD")
## [新浪财经](https://finance.sina.cn/?vt=4 "新浪财经")
深圳市[沃尔核材](https://finance.sina.com.cn/realstock/company/sz002130/nc.shtml)公告称拟开展套期保值。
| [名称](https://a.cn/n) | [价格](https://a.cn/p) |
![新浪财经公众号](//n.sinaimg.cn/finance/a.png "新浪财经公众号")
[沃尔核材 -0.91%](https://www.futunn.com/stock/002130-SZ)'''


def test_v2_web_excerpt_cleaning_keeps_link_text_and_drops_toolbars():
    cleaned = ('2026年08月24日 23:09 智通财经网\n\n'
               '深圳市沃尔核材公告称拟开展套期保值。\n| 名称 | 价格 |\n\n沃尔核材 -0.91%')
    assert clean_web_excerpt(PAGE_RESIDUE_V2) == cleaned
    batch = material(PAGE_RESIDUE_V2)
    admitted = admit_search_batch(batch, ticker='600519.SH', cutoff=batch.requests[0].cutoff,
                                  excerpt_policy=WEB_EXCERPT_POLICY)
    observation = admitted.observations[0]
    assert observation.source.content.text == cleaned and 'web_residue_removed' in observation.source.limitations
    assert observation.fact.statement == f'来源《测试公司报告》载明：{cleaned}'
    assert '](' not in observation.fact.statement


def test_page_residue_only_body_is_not_admitted_after_cleaning():
    batch = material('![](//i.sso.sina.com.cn/x.png)\n### [公司资料](https://a.cn/x)')
    admitted = admit_search_batch(batch, ticker='600519.SH', cutoff=batch.requests[0].cutoff,
                                  excerpt_policy=WEB_EXCERPT_POLICY)
    assert not admitted.observations and admitted.rejections[0].startswith('original_body_missing:')
