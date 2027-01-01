import { defaultUrlTransform } from "react-markdown";

const EMAIL = String.raw`[\w.+-]+@[\w-]+(?:\.[\w-]+)+`;
// Plain ASCII only: Chinese has no space between an address and the words after it.
const WEB = String.raw`(?:https?:\/\/|www\.)[^\s<>()\[\]*\x60|\x80-\uffff]*[^\s<>()\[\]*\x60|\x80-\uffff.,;:!?'"]`;
/**
 * Singapore numbers only: 8 digits, or 1800 with 7. Longer runs are reference
 * numbers, and "3000-6000" is a range: numbers written with a dash start with 6, 8 or 9.
 */
const PHONE = String.raw`(?<![\w$-])(?:\+65[ -]?)?(?:[3689]\d{3} ?\d{4}|[689]\d{3}-\d{4}|1800(?:[ -]?\d){7})(?![\w-])`;
// Code and existing Markdown links come first, so they are matched whole and left alone.
const CONTACT = new RegExp(String.raw`\x60[^\x60\n]*\x60|\[(?:[^\[\]]|\[[^\]]*\])*\]\((?:\S+?\s+"(?:\\.|[^"\\])*"|[^)]*)\)|<[^>\s]+>|(${EMAIL})|(${WEB})|(${PHONE})`, "g");

/** Turn the phone numbers, emails and web addresses typed in scheme text into Markdown links. */
export function linkContacts(text: string): string {
  return text.replace(CONTACT, (match, email?: string, web?: string, phone?: string) => {
    if (email) return `[${email}](mailto:${email})`;
    if (web) return `[${web}](${web.startsWith("www.") ? `https://${web}` : web})`;
    if (phone) return `[${phone}](${phoneHref(phone)})`;
    return match;
  });
}

/** Spaces and dashes are for reading. The tel: format does not allow the spaces. */
export const phoneHref = (phone: string) => `tel:${phone.replace(/[\s-]/g, "")}`;

/** For react-markdown, which drops every address it does not know is safe, "tel:" included. */
export const keepPhoneLinks = (url: string) =>
  url.startsWith("tel:") ? url : defaultUrlTransform(url);
