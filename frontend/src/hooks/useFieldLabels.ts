import { useEffect, useState } from "react";
import { getConfig } from "../api/client";

let cached: Promise<Record<string, string>> | null = null;

/** Server-owned Chinese labels for saved `table.field` financial codes; empty until loaded or on failure. */
export function useFieldLabels(): Record<string, string> {
  const [labels, setLabels] = useState<Record<string, string>>({});
  useEffect(() => {
    let active = true;
    cached ??= getConfig().then(config => config.financial_field_labels ?? {});
    cached.then(next => { if (active) setLabels(next); }, () => { cached = null; });
    return () => { active = false; };
  }, []);
  return labels;
}
