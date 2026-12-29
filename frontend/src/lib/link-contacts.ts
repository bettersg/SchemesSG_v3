import { defaultUrlTransform } from "react-markdown";

const EMAIL = String.raw`[\w.+-]+@[\w-]+(?:\.[\w-]+)+`;
const WEB = String.raw`(?:https?:\/\/|www\.)[^\s<>()\[\]]*[^\s<>()\[\].,;:!?'"’”]`;
/** Singapore numbers only: 8 digits, or 1800 with 7. Longer runs are reference numbers. */
const PHONE = String.raw`(?<![\d$-])(?:\+65[ -]?)?(?:[3689]\d{3}[ -]?\d{4}|1800(?:[ -]?\d){7})(?![\d-])`;
// Existing Markdown links come first, so they are matched whole and left alone.
const CONTACT = new RegExp(String.raw`\[[^\]]*\]\([^)]*\)|<[^>\s]+>|(${EMAIL})|(${WEB})|(${PHONE})`, "g");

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
