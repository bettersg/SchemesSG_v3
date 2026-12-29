/**
 * What people look for first in a scheme: amounts, percentages, ages and how
 * long things take. Strict on purpose, because a wrong highlight misleads and a
 * missed one costs nothing.
 */
const AGE_UNIT = String.raw`\s*years?(?:\s+old|\s+of\s+age)?`;
/** "18", "1.5" or "18 months", and never part of a longer number. */
const AGE = String.raw`\d{1,2}(?:\.\d)?(?!\d)(?:\s*(?:months?|weeks?)\b)?`;
const RANGE = String.raw`(?<![\d.])${AGE}\s*(?:to|and|-|–)\s*${AGE}`;
const KEY_FACT = new RegExp(
  [
    String.raw`(?:\bS)?\$\s?\d(?:[\d,]*\d)?(?:\.\d+)?(?:\s?(?:million|k)\b)?`,
    String.raw`\b\d{1,3}(?:\.\d+)?%`,
    String.raw`\bage[ds]?\s+(?:between\s+)?(?:${RANGE}|${AGE})(?:${AGE_UNIT})?(?:\s+(?:and|or)\s+(?:above|below|older|over|under|younger))?`,
    String.raw`\b(?:at least|above|below|over|under)\s+\d{1,2}${AGE_UNIT}`,
    String.raw`${RANGE}${AGE_UNIT}`,
    String.raw`\b\d{1,2}\s*years?\s+(?:old|of age|and above|or older)`,
    String.raw`\b(?:\d{1,2}\s*(?:to|-|–)\s*)?\d{1,3}\s*(?:working days|weeks|months)\b`,
  ].join("|"),
  "gi",
);

export type HastNode = {
  type: string;
  value?: string;
  tagName?: string;
  properties?: Record<string, unknown>;
  children?: HastNode[];
};

/** A rehype plugin that wraps each key fact in `<mark>`. Links are left alone. */
export function markKeyFacts() {
  const visit = (node: HastNode) => {
    if (!node.children || node.tagName === "a") return;
    node.children = node.children.flatMap((child): HastNode[] => {
      if (child.type !== "text" || !child.value) {
        visit(child);
        return [child];
      }
      const parts: HastNode[] = [];
      let end = 0;
      for (const { 0: fact, index } of child.value.matchAll(KEY_FACT)) {
        if (index > end) parts.push({ type: "text", value: child.value.slice(end, index) });
        parts.push({ type: "element", tagName: "mark", properties: {}, children: [{ type: "text", value: fact }] });
        end = index + fact.length;
      }
      if (end < child.value.length) parts.push({ type: "text", value: child.value.slice(end) });
      return parts;
    });
  };
  return visit;
}
