import { AGENT_LABELS } from "./readerExplanation";

/** Display labels for current research actors, keyed by `native.<role>` actor id. */
export const ROLE_LABELS_ZH: Record<string, string> = Object.fromEntries(
  Object.entries(AGENT_LABELS).map(([role, label]) => [`native.${role}`, label]));
