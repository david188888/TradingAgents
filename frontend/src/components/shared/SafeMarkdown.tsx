/**
 * Sanitized markdown renderer with two typographic modes.
 *
 * - "prose": parses markdown via react-markdown + remark-gfm, sanitized
 *   through rehype-sanitize defaultSchema. For LLM-authored reports.
 * - "data": byte-faithful preformatted monospace, no markdown parsing.
 *   For machine payloads (JSON, prompts, raw vendor values).
 *
 * Safety: sanitization happens in the HAST pipeline, not via pre-escaping
 * the source string, so markdown stays parseable while embedded markup
 * stays inert. Anchor hrefs are restricted to http/https in the component
 * override without widening the sanitize schema.
 *
 * Optional citations: bracketed saved references such as `[I1]`, `[E12]` or `[NUM3]`
 * become internal `#cite-` links before parsing, and the caller decides how
 * each resolvable reference renders. Unresolved references stay plain text.
 */
import { createContext, useContext } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeSanitize, { defaultSchema } from "rehype-sanitize";

export interface SafeMarkdownProps {
  content: string;
  mode?: "prose" | "data";
  className?: string;
  citations?: (ref: string) => React.ReactNode | null;
}

const CITATION = /\[((?:[IE]|NUM)\d+)\](?!\()/g;
// Context keeps the `a` override a stable component, so citation buttons are not remounted.
const Citations = createContext<SafeMarkdownProps["citations"]>(undefined);

function Anchor(props: React.AnchorHTMLAttributes<HTMLAnchorElement>): JSX.Element {
  const { href, children, ...rest } = props;
  const citations = useContext(Citations);
  if (href?.startsWith("#cite-") && citations) {
    const ref = href.slice(6);
    return <>{citations(ref) ?? `[${ref}]`}</>;
  }
  if (!href || !/^https?:\/\//i.test(href)) {
    return <>{children}</>;
  }
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      {...rest}
    >
      {children}
    </a>
  );
}

export function SafeMarkdown({
  content,
  mode = "prose",
  className,
  citations,
}: SafeMarkdownProps): JSX.Element {
  if (mode === "data") {
    return (
      <pre className={["datablock", className].filter(Boolean).join(" ")}>
        {content}
      </pre>
    );
  }

  return (
    <Citations.Provider value={citations}>
      <div className={["prose", className].filter(Boolean).join(" ")}>
        <ReactMarkdown
          remarkPlugins={[remarkGfm]}
          rehypePlugins={[[rehypeSanitize, defaultSchema]]}
          components={{
            a: Anchor,
          }}
        >
          {citations ? content.replace(CITATION, (_, ref: string) => `[${ref}](#cite-${ref})`) : content}
        </ReactMarkdown>
      </div>
    </Citations.Provider>
  );
}
