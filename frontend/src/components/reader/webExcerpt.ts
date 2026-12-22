// Display-only mirror of research/search_admission.py `clean_web_excerpt` (current policy,
// web-residue-cleaning-v2), so runs saved before or under older cleaning read cleanly.
// Saved text is never changed and stays reachable.
const TARGET = String.raw`\((?:[^()\s]|\([^()\s]*\))*(?:[ \t]+"[^"\n]*")?\)`;
const IMAGE = new RegExp(String.raw`!\[[^\[\]\n]*\]` + TARGET, "g");
const SCRIPT_LINK = /\[([^[\]\n]*)\]\(\s*javascript:(?:[^()\n]|\([^()\n]*\))*\)/gi;
const SHORT_LINK = String.raw`\[[^\]\n]{0,8}\]` + TARGET;
const NAV_LINE = new RegExp(String.raw`^[ \t]*(?:#{1,6}[ \t]*|[-*+][ \t]+)?` + SHORT_LINK
  + String.raw`(?:[ \t>›»|/·\-]*` + SHORT_LINK + String.raw`)*[ \t|/·\-]*(?:[>›»][ \t]*[^[\]()>›»\n]{0,6})?$`, "gm");
const LINK = new RegExp(String.raw`\[([^\[\]\n]*)\]` + TARGET, "g");
const TOOLBAR_WORD = /^[^\s[\]()|。，、；：！？,.;:!?]{1,6}$/u;

// Share/font toolbars: two or more short links mixed only with short bare words.
function isToolbarLine(line: string): boolean {
  const texts = [...line.matchAll(LINK)].map(match => match[1]);
  return texts.length >= 2 && texts.every(text => [...text].length <= 8)
    && line.replace(LINK, " ").split(/\s+/).filter(Boolean).every(word => TOOLBAR_WORD.test(word));
}

/** Remove image Markdown, javascript: links, navigation and toolbar lines; keep link text only. */
export function cleanWebExcerpt(text: string): string {
  return text.replace(IMAGE, "").replace(SCRIPT_LINK, "$1").replace(NAV_LINE, "")
    .split("\n").map(line => isToolbarLine(line) ? "" : line).join("\n")
    .replace(LINK, "$1")
    .replace(/\n[ \t]*(?:\n[ \t]*)+\n/g, "\n\n").trim();
}
