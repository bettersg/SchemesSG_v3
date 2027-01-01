import { defaultUrlTransform } from "react-markdown";

const EMAIL = String.raw`[\w.+-]+@[\w-]+(?:\.[\w-]+)+`;
// Plain ASCII only: Chinese has no space between an address and the words after it.
const WEB_CHAR = String.raw`[^\s<>()\[\]*\x60|\x80-\uffff]`;
// Brackets belong to an address only as a pair, as in ".../scheme-(kifas)".
const WEB = String.raw`(?:https?:\/\/|www\.)(?:${WEB_CHAR}|\(${WEB_CHAR}*\))*(?:(?![.,;:!?'"])${WEB_CHAR}|\(${WEB_CHAR}*\))`;
/**
 * Singapore numbers only: 8 digits, or 1800 with 7. Longer runs are reference
 * numbers, and "3000-6000" is a range: numbers written with a dash start with 6, 8 or 9,
 * and don't have round hundreds on both sides.
 */
const PHONE = String.raw`(?<![\w$-])(?:\+65[ -]?)?(?:[3689]\d{3} ?\d{4}|(?!\d\d00-\d\d00)[689]\d{3}-\d{4}|1800(?:[ -]?\d){7})(?![\w-])`;
const CONTACT = new RegExp(`(${EMAIL})|(${WEB})|${PHONE}`, "g");

type MarkdownNode = { type: string; value?: string; url?: string; children?: MarkdownNode[] };

function linkText(text: string): MarkdownNode[] {
  const nodes: MarkdownNode[] = [];
  let end = 0;
  for (const match of text.matchAll(CONTACT)) {
    const [value, email, web] = match;
    const url = email ? `mailto:${email}` : web ? (web.startsWith("www.") ? `https://${web}` : web) : phoneHref(value);
    nodes.push({ type: "text", value: text.slice(end, match.index) }, { type: "link", url, children: [{ type: "text", value }] });
    end = match.index + value.length;
  }
  return [...nodes, { type: "text", value: text.slice(end) }];
}

/**
 * A remark plugin that links the phone numbers, emails and web addresses typed in text.
 * It runs after the text is parsed: Markdown written around an address first would
 * break bold in Chinese and Tamil, where the next word touches it.
 */
export function linkContacts() {
  const visit = (node: MarkdownNode) => {
    if (!node.children || node.type === "link" || node.type === "linkReference") return;
    node.children.forEach(visit);
    node.children = node.children.flatMap((child) => (child.type === "text" ? linkText(child.value!) : [child]));
  };
  return visit;
}

/** Spaces and dashes are for reading. The tel: format does not allow the spaces. */
export const phoneHref = (phone: string) => `tel:${phone.replace(/[\s-]/g, "")}`;

/** For react-markdown, which drops every address it does not know is safe, "tel:" included. */
export const keepPhoneLinks = (url: string) =>
  url.startsWith("tel:") ? url : defaultUrlTransform(url);
