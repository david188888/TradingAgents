"""Pure admission of saved web observations; summaries do not become facts."""

import hashlib
import re
from datetime import date, datetime, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from tradingagents.agents.schemas._evidence import (
    RecordClaimV1,
    SourceContentV1,
    SourceEvidenceV1,
)
from tradingagents.agents.schemas._search import AdmissionBatchV1, AdmittedObservationV1
from tradingagents.research.native_versions import (
    WEB_EXCERPT_POLICY,
    WEB_EXCERPT_POLICY_V1,
    WEB_EXCERPT_POLICY_V2,
)

SHANGHAI = ZoneInfo('Asia/Shanghai')
# Markdown link target allowing one level of nested parentheses, e.g. javascript:void(0).
_TARGET = r'\((?:[^()\s]|\([^()\s]*\))*\)'
# v2 also accepts a quoted link title: (url "title").
_TITLED_TARGET = r'\((?:[^()\s]|\([^()\s]*\))*(?:[ \t]+"[^"\n]*")?\)'
_SCRIPT_LINK = re.compile(r'\[([^\[\]\n]*)\]\(\s*javascript:(?:[^()\n]|\([^()\n]*\))*\)', re.I)


def _nav_line(target):
    # A line made only of short links and crumb separators is page navigation.
    short = r'\[[^\]\n]{0,8}\]' + target
    return re.compile(r'^[ \t]*(?:#{1,6}[ \t]*|[-*+][ \t]+)?' + short
                      + r'(?:[ \t>›»|/·\-]*' + short + r')*[ \t|/·\-]*(?:[>›»][ \t]*[^\[\]()>›»\n]{0,6})?$', re.M)


_IMAGE = re.compile(r'!\[[^\[\]\n]*\]' + _TARGET)
_NAV_LINE = _nav_line(_TARGET)
_TITLED_IMAGE = re.compile(r'!\[[^\[\]\n]*\]' + _TITLED_TARGET)
_TITLED_NAV_LINE = _nav_line(_TITLED_TARGET)
_LINK = re.compile(r'\[([^\[\]\n]*)\]' + _TITLED_TARGET)
_TOOLBAR_WORD = re.compile(r'[^\s\[\]()|。，、；：！？,.;:!?]{1,6}')


def _toolbar_line(line, link_lists=False):
    # Share/font toolbars: two or more short links mixed only with short bare words.
    # v3 link lists: three or more links with only separators between them.
    parts = _LINK.split(line)
    texts, rest = parts[1::2], ' '.join(parts[::2])
    return ((len(texts) >= 2 and all(len(text) <= 8 for text in texts)
             and all(_TOOLBAR_WORD.fullmatch(word) for word in rest.split()))
            or (link_lists and len(texts) >= 3 and not rest.strip(' \t|·/、,，-')))


# v3 additions. Every pattern is linear: bounded or non-overlapping quantifiers only.
_ENTITIES = (('&nbsp;', ' '), ('&gt;', '>'), ('&lt;', '<'), ('&quot;', '"'), ('&#39;', "'"), ('&amp;', '&'))
# Link text spanning lines: the first newline splits the text, so matching stays linear.
_SPAN_LINK = re.compile(r'\[([^\[\]\n]{0,200}\n[^\[\]]{0,200})\](' + _TITLED_TARGET + ')')
# An excerpt cut at 4000 characters can end inside a link or image target.
_TAIL_LINK = re.compile(r'(!?)\[([^\[\]\n]*)\]\([^()\n]*\Z')
_HEADING = re.compile(r'^[ \t]*#{1,6}(?:[ \t]+|$)', re.M)
_EMPTY_ROW = re.compile(r'^[ \t:\-]*\|[ \t|:\-]*(?:\n|\Z)', re.M)
_LIST_MARK = re.compile(r'^[ \t]*[-*+][ \t]+')
_WORD = re.compile(r'[^\s>›»|/·]+')
# Sentence punctuation, a label colon, quoted text, or English clause punctuation marks content.
_SENTENCE = re.compile(r'[。！？!?：“”"「」《》]|[,.;:](?:[ \t]|$)')
_AMOUNT = re.compile(r'\d[ \t]*[%％元万亿萬億股手倍个個家只点]')
_NUMBER = re.compile(r'[+\-(]*\d[\d.,:%\-)]*')
_DIGIT = re.compile(r'\d')
_LINKED_LINE = re.compile(r'^.*\]\(.*$', re.M)
_LETTERS = re.compile(r'[^\W\d_]')
_UI_WORDS = frozenset({'分享', '微信', '微博', 'QQ', 'QQ空间', '腾讯QQ', '朋友圈', '点赞', '收藏', '评论', '举报', '打印',
                       '关闭', '更多', '查看更多', '登录', '注册', '首页', '正文', '返回', '返回顶部', '简体', '繁體', '繁体',
                       '简体中文', '繁體中文', '繁体中文', '下载', '扫一扫', '复制链接', '字号', '大', '中', '小'})


def _strip_comments(text):
    # str.find keeps unclosed `<!--` linear; a non-greedy regex would rescan to the end.
    parts, start = [], 0
    while (open_at := text.find('<!--', start)) >= 0 and (close_at := text.find('-->', open_at + 4)) >= 0:
        parts.append(text[start:open_at])
        start = close_at + 3
    return ''.join(parts) + text[start:]


def _short(word):
    return len(word) <= 6 or (word.isascii() and len(word) <= 12)


def _menu_words(line):
    """Words of a possible menu line; None for English, sentences, quotes, amounts, numbers or table rows."""
    if line.isascii() or line.count('|') >= 2 or _SENTENCE.search(line) or _AMOUNT.search(line):
        return None
    words = _WORD.findall(_LIST_MARK.sub('', line))
    if 2 * sum(map(str.isascii, words)) > len(words) or (_DIGIT.search(line) and any(map(_NUMBER.fullmatch, words))):
        return None
    return words


def _labels_row(words, following):
    # A column header labels the next row: that row carries digits and about as many words.
    return len(words) >= 3 and bool(_DIGIT.search(following)) and abs(len(_WORD.findall(following)) - len(words)) <= 1


def _drop_menus(lines):
    """Drop UI-word lines, lines of five or more words (at most a tenth long or with digits), and short-word runs."""
    filled = [index for index, line in enumerate(lines) if line.strip()]
    following = dict(zip(filled, filled[1:], strict=False))
    keep, run, run_words = [True] * len(lines), [], 0
    for index in [*filled, None]:
        words = None if index is None else _menu_words(lines[index])
        if words and index in following and _labels_row(words, lines[following[index]]):
            words = None
        digits = sum(1 for word in words if _DIGIT.search(word)) if words and _DIGIT.search(lines[index]) else 0
        short = sum(map(_short, words)) if words else 0
        if words and not digits and all(word in _UI_WORDS for word in words):
            keep[index] = False
            continue
        if words and not digits and short == len(words):
            run.append(index)
            run_words += len(words)
            continue
        if run_words >= 5:
            for dropped in run:
                keep[dropped] = False
        run, run_words = [], 0
        if words and len(words) >= 5 and (len(words) - short) * 10 <= len(words) and digits * 10 <= len(words):
            keep[index] = False
    return [line for line, kept in zip(lines, keep, strict=True) if kept]


def _meaningful(line):
    letters = len(_LETTERS.findall(line))
    return bool(_SENTENCE.search(line) or letters >= 8 or (letters >= 2 and _DIGIT.search(line)))


def _menu_prefix_end(line):
    """End of eight or more leading menu words before content on a page flattened into one line, else 0."""
    end = short = kept = 0
    for count, match in enumerate(_WORD.finditer(line), 1):
        word = match[0]
        if (_SENTENCE.search(word) or _AMOUNT.search(word) or _NUMBER.fullmatch(word)
                or (not _short(word) and _DIGIT.search(word))):
            break
        short += _short(word)
        if _short(word) and not word.isascii() and short >= 0.85 * count:
            end, kept = match.end(), count
    # A table row keeps its cells; a menu that is the whole line was handled by _drop_menus.
    return end if kept >= 8 and '|' not in line[:end] and line[end:].strip() else 0


def _clean_v3(text):
    text = _strip_comments(text)
    for entity, char in _ENTITIES:
        text = text.replace(entity, char)
    text = _SPAN_LINK.sub(lambda m: '[' + ' '.join(m[1].split()) + ']' + m[2], text)
    text = _TAIL_LINK.sub(lambda m: '' if m[1] else m[2], text.rstrip())
    text = _SCRIPT_LINK.sub(r'\1', _TITLED_IMAGE.sub('', text))
    text = _TITLED_NAV_LINE.sub('', text)
    text = _LINKED_LINE.sub(lambda m: '' if _toolbar_line(m[0], link_lists=True) else m[0], text)
    text = _EMPTY_ROW.sub('', _HEADING.sub('', _LINK.sub(r'\1', text)))
    lines = _drop_menus(text.split('\n'))
    # Start at the first meaningful line; an excerpt without one is kept whole.
    lines = lines[next((index for index, line in enumerate(lines) if _meaningful(line)), 0):]
    if lines:
        lines[0] = lines[0][_menu_prefix_end(lines[0]):].lstrip()
    return '\n'.join(lines)


def clean_web_excerpt(text: str, policy: str = WEB_EXCERPT_POLICY) -> str:
    """Remove image Markdown, javascript: links (keeping their text) and navigation-only lines.

    v2 also reads quoted link titles, drops share-toolbar lines and reduces remaining
    links to their text; the URL of the page itself stays on the source. v3 also removes
    HTML comments and entities, heading markers, empty table rows, plain-text menus,
    multi-line and listed links, and starts at the first meaningful line.
    """
    if policy == WEB_EXCERPT_POLICY_V1:
        text = _SCRIPT_LINK.sub(r'\1', _IMAGE.sub('', text))
        text = _NAV_LINE.sub('', text)
    elif policy == WEB_EXCERPT_POLICY_V2:
        text = _SCRIPT_LINK.sub(r'\1', _TITLED_IMAGE.sub('', text))
        text = _TITLED_NAV_LINE.sub('', text)
        text = '\n'.join('' if _toolbar_line(line) else line for line in text.split('\n'))
        text = _LINK.sub(r'\1', text)
    else:
        text = _clean_v3(text)
    return re.sub(r'\n[ \t]*(?:\n[ \t]*)+\n', '\n\n', text).strip()


def web_source_title(title: str) -> str:
    """A bare-URL page title reads as host and path tail (v3)."""
    if not re.fullmatch(r'https?://\S+', title.strip()):
        return title
    parts = urlsplit(title.strip())
    tail = parts.path.rstrip('/').rsplit('/', 1)[-1]
    return f'{parts.hostname}/…/{tail}' if tail else (parts.hostname or title)


def _material_hits(batch, ticker):
    for hit in batch.hits:
        if hit.document is None:
            yield hit
            continue
        document = hit.document
        if document.security_id[:6] != ticker[:6]:
            continue
        header = f'公司代码：{document.security_id[:6]}\n{document.title}\n'
        for page in document.pages:
            text = header+page.text
            yield hit.model_copy(update={'url': hit.url.split('#')[0]+f'#page={page.page}',
                'content': text, 'truncated': page.truncated or len(text) > 4000})


def admit_search_batch(batch, *, ticker: str, cutoff: date, excerpt_policy: str | None = None) -> AdmissionBatchV1:
    cutoff = date.fromisoformat(cutoff) if isinstance(cutoff, str) else cutoff
    now = datetime.now(timezone.utc)
    observations, rejections = [], []
    for hit in _material_hits(batch, ticker):
        # PDF pages are parsed documents; only web page bodies carry page residue.
        # The fact statement below quotes this same cleaned body.
        cleaned = (excerpt_policy in (WEB_EXCERPT_POLICY_V1, WEB_EXCERPT_POLICY_V2, WEB_EXCERPT_POLICY)
                   and hit.document is None)
        body = clean_web_excerpt(hit.content, excerpt_policy) if cleaned else hit.content
        if not body.strip():
            rejections.append('original_body_missing:' + hit.canonical_url)
            continue
        published = hit.published_at
        if published is None or published.astimezone(SHANGHAI).date() > cutoff:
            rejections.append('publication_unverified_or_after_cutoff:' + hit.canonical_url)
            continue
        host = urlsplit(hit.url).hostname or ''
        official = any(host == domain or host.endswith('.'+domain)
                       for domain in ('cninfo.com.cn', 'sse.com.cn', 'szse.cn', 'bse.cn', 'gov.cn'))
        immutable_report = official and urlsplit(hit.url).path.lower().endswith('.pdf')
        if cutoff < now.astimezone(SHANGHAI).date() and not immutable_report:
            rejections.append('historical_vintage_unverified:' + hit.canonical_url)
            continue
        linked = [r for r in batch.requests if r.provider == hit.provider]
        if batch.outcomes:
            ids = {o.task_id for o in batch.outcomes if any(h.url.split('#')[0] == hit.url.split('#')[0] or h.canonical_url == hit.canonical_url for h in o.hits)}
            linked = [r for r in linked if r.task_id in ids]
        scopes = {(r.role, r.capability) for r in linked}
        if not scopes:
            rejections.append('search_task_scope_missing:' + hit.canonical_url)
            continue
        text = body[:4000]
        title = web_source_title(hit.title) if cleaned and excerpt_policy == WEB_EXCERPT_POLICY else hit.title
        digest = hashlib.sha256(text.encode()).hexdigest()
        family = hit.family_id or hit.canonical_url
        family_id = 'web.' + hashlib.sha256(family.encode()).hexdigest()
        for role, capability in sorted(scopes):
            identity = hashlib.sha256((hit.url+hit.title+published.isoformat()+digest+role+capability).encode()).hexdigest()
            eid = 'web.' + identity
            try:
                source = SourceEvidenceV1(evidence_id=eid, source_name=f'web.{host}',
                    source_kind='official' if official else 'media', source_family_id=family_id,
                    availability='available', public_url=hit.url, published_at=published,
                    usable_as_of=published, captured_at=now,
                    content=SourceContentV1(kind='excerpt', text=text,
                        locator_label='PDF '+urlsplit(hit.url).fragment if hit.document else '网页原文起始片段',
                        content_sha256=digest, truncated=hit.truncated or len(body) > 4000),
                    limitations=('source_reported_not_independently_verified', 'selected_web_excerpt',
                                 'native_dimension:'+role, 'web_capability:'+capability,
                                 *(('provider_date_estimate',) if hit.provider == 'tavily' else ()),
                                 *(('web_residue_removed',) if body != hit.content else ()),
                                 *(('publication_day_precision',) if hit.published_precision == 'day' else ())))
                fact = RecordClaimV1(claim_id='fact.'+identity, kind='fact',
                    statement=f'来源《{title[:120]}》载明：{text[:1000]}', evidence_ids=(eid,),
                    limitations=('source_reported_observation', 'native_dimension:'+role,
                                 'web_capability:'+capability))
                observations.append(AdmittedObservationV1(source=source, fact=fact, role=role, capability=capability))
            except ValidationError:
                rejections.append('source_contract_unqualified:' + hit.canonical_url)
    return AdmissionBatchV1(batch_id=batch.batch_id, observations=tuple(observations),
                             rejections=tuple(dict.fromkeys(rejections)))
