// Display-only mirror of research/search_admission.py `clean_web_excerpt` (current policy,
// web-residue-cleaning-v3), so runs saved before or under older cleaning read cleanly.
// Saved text is never changed and stays reachable. Every pattern stays linear.
const TARGET = String.raw`\((?:[^()\s]|\([^()\s]*\))*(?:[ \t]+"[^"\n]*")?\)`;
const IMAGE = new RegExp(String.raw`!\[[^\[\]\n]*\]` + TARGET, "g");
const SCRIPT_LINK = /\[([^[\]\n]*)\]\(\s*javascript:(?:[^()\n]|\([^()\n]*\))*\)/gi;
const SHORT_LINK = String.raw`\[[^\]\n]{0,8}\]` + TARGET;
const NAV_LINE = new RegExp(String.raw`^[ \t]*(?:#{1,6}[ \t]*|[-*+][ \t]+)?` + SHORT_LINK
  + String.raw`(?:[ \t>›»|/·\-]*` + SHORT_LINK + String.raw`)*[ \t|/·\-]*(?:[>›»][ \t]*[^[\]()>›»\n]{0,6})?$`, "gm");
const LINK = new RegExp(String.raw`\[([^\[\]\n]*)\]` + TARGET, "g");
const TOOLBAR_WORD = /^[^\s[\]()|。，、；：！？,.;:!?]{1,6}$/u;
const ENTITIES: [string, string][] = [["&nbsp;", " "], ["&gt;", ">"], ["&lt;", "<"], ["&quot;", '"'], ["&#39;", "'"], ["&amp;", "&"]];
// Link text spanning lines: the first newline splits the text.
const SPAN_LINK = new RegExp(String.raw`\[([^\[\]\n]{0,200}\n[^\[\]]{0,200})\](` + TARGET + ")", "g");
// An excerpt cut at 4000 characters can end inside a link or image target.
const TAIL_LINK = /(!?)\[([^[\]\n]*)\]\([^()\n]*$/;
const HEADING = /^[ \t]*#{1,6}(?:[ \t]+|$)/gm;
const EMPTY_ROW = /^[ \t:-]*\|[ \t|:-]*(?:\n|$(?![\s\S]))/gm;
const LINKED_LINE = /^.*\]\(.*$/gm;
const LIST_MARK = /^[ \t]*[-*+][ \t]+/;
const WORD = /[^\s>›»|/·]+/gu;
// Sentence punctuation, a label colon, quoted text, or English clause punctuation marks content.
const SENTENCE = /[。！？!?：“”"「」《》]|[,.;:](?:[ \t]|$)/u;
const AMOUNT = /\p{Nd}[ \t]*[%％元万亿萬億股手倍个個家只点]/u;
const NUMBER = /^[+\-(]*\p{Nd}[\p{Nd}.,:%\-)]*$/u;
const DIGIT = /\p{Nd}/u;
const LETTERS = /\p{L}/gu;
const ASCII = /^[\x00-\x7f]*$/;
const UI_WORDS = new Set(["分享", "微信", "微博", "QQ", "QQ空间", "腾讯QQ", "朋友圈", "点赞", "收藏", "评论", "举报", "打印",
  "关闭", "更多", "查看更多", "登录", "注册", "首页", "正文", "返回", "返回顶部", "简体", "繁體", "繁体",
  "简体中文", "繁體中文", "繁体中文", "下载", "扫一扫", "复制链接", "字号", "大", "中", "小"]);
const STATEMENT = /^来源《([^\n]*?)》载明：/;

const length = (text: string) => [...text].length;
const isShort = (word: string) => length(word) <= 6 || (ASCII.test(word) && length(word) <= 12);

// Share/font toolbars: two or more short links mixed only with short bare words;
// link lists: three or more links with only separators between them.
function isLinkResidue(line: string): boolean {
  const parts = line.split(LINK);
  const texts = parts.filter((_, index) => index % 2 === 1);
  const rest = parts.filter((_, index) => index % 2 === 0).join(" ");
  return (texts.length >= 2 && texts.every(text => length(text) <= 8)
      && rest.split(/\s+/).filter(Boolean).every(word => TOOLBAR_WORD.test(word)))
    || (texts.length >= 3 && !rest.replace(/^[ \t|·/、,，-]+|[ \t|·/、,，-]+$/g, ""));
}

function stripComments(text: string): string {
  const parts: string[] = [];
  let start = 0;
  for (let open = text.indexOf("<!--"); open >= 0; open = text.indexOf("<!--", start)) {
    const close = text.indexOf("-->", open + 4);
    if (close < 0) break;
    parts.push(text.slice(start, open));
    start = close + 3;
  }
  return parts.join("") + text.slice(start);
}

/** Words of a possible menu line; null for English, sentences, quotes, amounts, numbers or table rows. */
function menuWords(line: string): string[] | null {
  if (ASCII.test(line) || line.split("|").length > 2 || SENTENCE.test(line) || AMOUNT.test(line)) return null;
  const words = line.replace(LIST_MARK, "").match(WORD) ?? [];
  if (2 * words.filter(word => ASCII.test(word)).length > words.length
    || (DIGIT.test(line) && words.some(word => NUMBER.test(word)))) return null;
  return words;
}

// A column header labels the next row: that row carries digits and about as many words.
function labelsRow(words: string[], following: string): boolean {
  return words.length >= 3 && DIGIT.test(following) && Math.abs((following.match(WORD) ?? []).length - words.length) <= 1;
}

/** Drop UI-word lines, lines of five or more words (at most a tenth long or with digits), and short-word runs. */
function dropMenus(lines: string[]): string[] {
  const filled = lines.flatMap((line, index) => line.trim() ? [index] : []);
  const keep = lines.map(() => true);
  let run: number[] = [], runWords = 0;
  filled.forEach((index, position) => {
    const next = filled[position + 1];
    let words = menuWords(lines[index]);
    if (words?.length && next !== undefined && labelsRow(words, lines[next])) words = null;
    const digits = words && DIGIT.test(lines[index]) ? words.filter(word => DIGIT.test(word)).length : 0;
    const short = words ? words.filter(isShort).length : 0;
    if (words?.length && !digits && words.every(word => UI_WORDS.has(word))) { keep[index] = false; return; }
    if (words?.length && !digits && short === words.length) { run.push(index); runWords += words.length; return; }
    if (runWords >= 5) run.forEach(dropped => { keep[dropped] = false; });
    run = []; runWords = 0;
    if (words && words.length >= 5 && (words.length - short) * 10 <= words.length && digits * 10 <= words.length) keep[index] = false;
  });
  if (runWords >= 5) run.forEach(dropped => { keep[dropped] = false; });
  return lines.filter((_, index) => keep[index]);
}

function isMeaningful(line: string): boolean {
  const letters = (line.match(LETTERS) ?? []).length;
  return SENTENCE.test(line) || letters >= 8 || (letters >= 2 && DIGIT.test(line));
}

/** End of eight or more leading menu words before content on a page flattened into one line, else 0. */
function menuPrefixEnd(line: string): number {
  let end = 0, short = 0, kept = 0, count = 0;
  for (const match of line.matchAll(WORD)) {
    const word = match[0];
    if (SENTENCE.test(word) || AMOUNT.test(word) || NUMBER.test(word) || (!isShort(word) && DIGIT.test(word))) break;
    count += 1;
    if (isShort(word)) short += 1;
    if (isShort(word) && !ASCII.test(word) && short >= 0.85 * count) { end = (match.index ?? 0) + word.length; kept = count; }
  }
  // A table row keeps its cells; a menu that is the whole line was handled by dropMenus.
  return kept >= 8 && !line.slice(0, end).includes("|") && line.slice(end).trim() ? end : 0;
}

function cleanBody(text: string): string {
  text = ENTITIES.reduce((current, [entity, char]) => current.replaceAll(entity, char), stripComments(text));
  text = text.replace(SPAN_LINK, (_, label: string, target: string) => `[${label.split(/\s+/).filter(Boolean).join(" ")}]${target}`)
    .trimEnd().replace(TAIL_LINK, (_, image: string, label: string) => image ? "" : label)
    .replace(IMAGE, "").replace(SCRIPT_LINK, "$1").replace(NAV_LINE, "")
    .replace(LINKED_LINE, line => isLinkResidue(line) ? "" : line)
    .replace(LINK, "$1").replace(HEADING, "").replace(EMPTY_ROW, "");
  let lines = dropMenus(text.split("\n"));
  // Start at the first meaningful line; an excerpt without one is kept whole.
  lines = lines.slice(Math.max(lines.findIndex(isMeaningful), 0));
  if (lines.length) lines[0] = lines[0].slice(menuPrefixEnd(lines[0])).trimStart();
  return lines.join("\n").replace(/\n[ \t]*(?:\n[ \t]*)+\n/g, "\n\n").trim();
}

/** A bare-URL page title reads as host and path tail. */
function sourceTitle(title: string): string {
  const match = /^https?:\/\/([^/?#\s]+)([^?#\s]*)\S*$/.exec(title.trim());
  if (!match) return title;
  const host = match[1].replace(/^.*@/, "").replace(/:\d*$/, "").toLowerCase();
  const tail = match[2].replace(/\/+$/, "").split("/").pop() ?? "";
  return tail ? `${host}/…/${tail}` : host;
}

/** Clean a saved web excerpt, or the quoted body and bare-URL title of a `来源《…》载明：` statement. */
export function cleanWebExcerpt(text: string): string {
  const statement = STATEMENT.exec(text);
  if (!statement) return cleanBody(text);
  return `来源《${sourceTitle(statement[1])}》载明：${cleanBody(text.slice(statement[0].length))}`;
}
