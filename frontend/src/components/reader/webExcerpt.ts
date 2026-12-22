// Display-only mirror of research/search_admission.py `clean_web_excerpt`, so runs saved
// before excerpt cleaning read cleanly. Saved text is never changed and stays reachable.
const TARGET = String.raw`\((?:[^()\s]|\([^()\s]*\))*\)`;
const IMAGE = new RegExp(String.raw`!\[[^\[\]\n]*\]` + TARGET, "g");
const SCRIPT_LINK = /\[([^[\]\n]*)\]\(\s*javascript:(?:[^()\n]|\([^()\n]*\))*\)/gi;
const SHORT_LINK = String.raw`\[[^\]\n]{0,8}\]` + TARGET;
const NAV_LINE = new RegExp(String.raw`^[ \t]*(?:#{1,6}[ \t]*|[-*+][ \t]+)?` + SHORT_LINK
  + String.raw`(?:[ \t>›»|/·\-]*` + SHORT_LINK + String.raw`)*[ \t|/·\-]*(?:[>›»][ \t]*[^[\]()>›»\n]{0,6})?$`, "gm");

/** Remove image Markdown, javascript: links (keeping their text) and navigation-only lines. */
export function cleanWebExcerpt(text: string): string {
  return text.replace(IMAGE, "").replace(SCRIPT_LINK, "$1").replace(NAV_LINE, "")
    .replace(/\n[ \t]*(?:\n[ \t]*)+\n/g, "\n\n").trim();
}
