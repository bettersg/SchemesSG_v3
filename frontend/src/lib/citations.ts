type HastNode = {
  type: string;
  value?: string;
  tagName?: string;
  properties?: Record<string, unknown>;
  children?: HastNode[];
};

/** A Markdown link target. Addresses and titles can both hold brackets. */
const CITATION = /\s*\[\d+\]\(https?:\/\/(?:[^\s()]|\([^\s()]*\))+(?:\s+"(?:\\.|[^"\\])*")?\)/gi;
/** A last word longer than this would leave a small phone, so it is not tied to its numbers. */
const MAX_TIED = 24;

/** `[2](https://… "title")` says where a fact comes from. Any other link text is an ordinary link. */
export const isCitation = (text: unknown, href: unknown) =>
  typeof text === "string" && /^\d+$/.test(text) && typeof href === "string" && /^https?:\/\//i.test(href);

/** The text as it reads. */
export const withoutCitations = (text: string) => text.replace(CITATION, "");

const isCitationNode = ({ tagName, properties, children }: HastNode) =>
  tagName === "a" && children?.length === 1 && isCitation(children[0].value, properties?.href);
const isSpace = ({ type, value }: HastNode) => type === "text" && !value?.trim();
const textOf = (node: HastNode): string => node.value ?? node.children?.map(textOf).join("") ?? "";

/** Takes the last word off the end of `nodes`, with any bold around it. */
function takeLastWord(nodes: HastNode[]): HastNode[] {
  while (nodes.length > 0 && isSpace(nodes[nodes.length - 1])) nodes.pop();
  const last = nodes.pop();
  if (!last) return [];
  if (last.type === "text") {
    const [, before, word] = /^([\s\S]*?)(\S+)\s*$/.exec(last.value!)!;
    if (word.length > MAX_TIED) {
      nodes.push(last);
      return [];
    }
    if (before) nodes.push({ type: "text", value: before });
    return [{ type: "text", value: word }];
  }
  if (textOf(last).length <= MAX_TIED) return [last];
  // Half a link is worse than a number on the next line.
  const inside = last.tagName === "a" ? [] : [...(last.children ?? [])];
  const word = takeLastWord(inside);
  nodes.push(word.length > 0 ? { ...last, children: inside } : last);
  return word.length > 0 ? [{ ...last, children: word }] : [];
}

/**
 * A rehype plugin that keeps citations on one line with each other and the word
 * before them. A browser may break beside a button whatever the space is, so
 * they share an element that never wraps.
 */
export function keepCitationsTogether() {
  const visit = (node: HastNode) => {
    if (!node.children) return;
    const out: HastNode[] = [];
    const queue = [...node.children];
    while (queue.length > 0) {
      const child = queue.shift()!;
      if (!isCitationNode(child)) {
        visit(child);
        out.push(child);
        continue;
      }
      const group = [...takeLastWord(out), child];
      while (queue.length > 0 && (isCitationNode(queue[0]) || (isSpace(queue[0]) && queue[1] && isCitationNode(queue[1])))) {
        const next = queue.shift()!;
        if (!isSpace(next)) group.push(next);
      }
      const spaced = group.flatMap((part, index) => (index > 0 ? [{ type: "text", value: " " }, part] : [part]));
      // A full stop after the number stays with it.
      const [stop] = /^[.,;:!?)]+/.exec(queue[0]?.value ?? "") ?? [];
      if (stop) {
        spaced.push({ type: "text", value: stop });
        queue[0] = { ...queue[0], value: queue[0].value!.slice(stop.length) };
      }
      out.push({ type: "element", tagName: "span", properties: { className: "whitespace-nowrap" }, children: spaced });
    }
    node.children = out;
  };
  return visit;
}
