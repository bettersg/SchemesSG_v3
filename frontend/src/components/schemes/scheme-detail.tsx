"use client";

import styles from "./scheme-detail.module.css";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Markdown from "react-markdown";
import { Fragment, type ReactNode, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowRight,
  Check,
  ChevronRight,
  ExternalLink,
  type LucideIcon,
  Mail,
  MapPin,
  Phone,
  Search,
  Share2,
} from "lucide-react";
import { Trans, useLingui } from "@lingui/react/macro";
import FeedbackPrompt from "@/components/feedback/feedback-prompt";
import StatusBanner from "@/components/feedback/status-banner";
import { CompactFooter } from "@/components/layout/footer";
import Citation from "@/components/schemes/citation";
import { OpensInNewTab } from "@/components/schemes/opens-in-new-tab";
import SchemeLogo from "@/components/schemes/scheme-logo";
import SchemeTags from "@/components/schemes/scheme-tags";
import SimilarSchemes from "@/components/schemes/similar-schemes";
import { useAutoGrowTextarea } from "@/hooks/use-auto-grow-textarea";
import { track } from "@/lib/analytics";
import { getCatalogCategoryPath } from "@/lib/catalog-seo";
import { isCitation, keepCitationsTogether, withoutCitations } from "@/lib/citations";
import { keepPhoneLinks, linkContacts, phoneHref } from "@/lib/link-contacts";
import {
  getSchemeCategory,
  resolveSchemeCategory,
} from "@/lib/design-system/categories";
import { termLabel } from "@/lib/design-system/term-labels";
import { CATEGORY_LABELS } from "@/lib/design-system/category-labels";
import { closingGlow, headerGlow, logoTint } from "@/lib/design-system/logo-tint";
import { timeout as motionTimeout } from "@/lib/design-system/motion";
import {
  productButtonProminent,
  productButtonSolidAmber,
  productPageShell,
  sectionHeading,
} from "@/lib/design-system/product-styles";
import { useChat } from "@/providers/chat-provider";
import type { SchemePageData } from "@/lib/scheme-page.server";
import { capitalize, cn, siteOf } from "@/lib/utils";
import type { BranchContact, Scheme } from "@/types/types";

const shell = "mx-auto w-full max-w-[68rem] px-5 sm:px-8";
/**
 * Text on the left, the logo and what to do next on the right. The header uses
 * it too, so a long name stops before the logo. Tablets get the phone layout:
 * a side column there leaves the text cramped beside mostly empty space.
 */
const columns =
  "lg:grid lg:grid-cols-[minmax(0,40rem)_17rem] lg:justify-between lg:gap-x-12";
const rule = "border-t border-(--schemes-ink)/15";
/** For scheme data: its own size, so English does not get the larger Chinese and Tamil minimum around it. */
const englishText = "text-base leading-relaxed";
/** The summary and details open the page, a step larger than the facts under them. */
const leadText = "text-[1.0625rem] leading-relaxed text-(--schemes-ink) md:text-lg md:leading-relaxed";
/** Longer than about 25 words, a summary is a paragraph, and bold paragraphs are hard to read. */
const MAX_BOLD_SUMMARY = 160;
/** A name longer than this would take four lines at the full size. */
const LONG_NAME = 60;
const focusRing =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--schemes-blue-600)";

// Scheme descriptions sometimes use literal bullet glyphs (• ● ‣ ·) on their
// own blank-line-separated lines instead of Markdown list syntax, which
// react-markdown renders as standalone paragraphs. Rewrite them into real list
// items so they render as one tight <ul>. Some use "–", some leave out the space
// after "•", and some indent their sub-points.
function normalizeBulletMarkdown(text: string): string {
  const BULLET = /^(\s*)(?:[•●‣·]\s*|–\s+)(?=\S)/;
  const isBullet = (line: string) => BULLET.test(line);
  const indentOf = (line: string) => BULLET.exec(line)![1].length;
  const out: string[] = [];
  let prevWasBullet = false;
  let listIndent = 0;

  for (const line of text.split("\n")) {
    if (isBullet(line)) {
      // Open the list with one blank line after a preceding paragraph; keep
      // consecutive bullets adjacent (no blank line) so the list stays tight.
      const prev = out[out.length - 1];
      if (!prevWasBullet && prev !== undefined && prev.trim() !== "") {
        out.push("");
      }
      if (!prevWasBullet) listIndent = indentOf(line);
      out.push(line.replace(BULLET, indentOf(line) > listIndent ? "  - " : "- "));
      prevWasBullet = true;
    } else if (line.trim() === "" && prevWasBullet) {
      // Swallow blank lines that merely separated bullets; keeps the list tight.
      continue;
    } else {
      // Close the list with a blank line before the following paragraph.
      if (prevWasBullet && line.trim() !== "") out.push("");
      out.push(line);
      prevWasBullet = false;
    }
  }
  return out.join("\n");
}

/** A link inside scheme text, or the source of a fact in it. */
function TextLink({ href = "", title, children }: { href?: string; title?: string; children?: ReactNode }) {
  if (isCitation(children, href)) return <Citation number={String(children)} href={href} title={title} />;
  const external = /^\s*https?:/i.test(href);
  // Web links are left to Enhanced Measurement, like the address link below.
  const onClick = () => {
    if (href.startsWith("tel:")) track("agency_contact_click", { contact_method: "phone" });
    if (href.startsWith("mailto:")) track("agency_contact_click", { contact_method: "email" });
  };
  return (
    <a
      href={href}
      onClick={onClick}
      {...(external && { target: "_blank", rel: "noopener noreferrer" })}
      className={cn("font-semibold text-(--schemes-blue-600) underline underline-offset-4 hover:no-underline", focusRing)}
    >
      {children}
      {external && <OpensInNewTab />}
    </a>
  );
}

/** Text from the scheme's record. It is English whatever language the page is in. */
function SchemeText({ text, className = englishText }: { text: string; className?: string }) {
  return (
    <div lang="en" className={cn(styles.prose, "max-w-[68ch] wrap-anywhere", className)}>
      <Markdown components={{ a: TextLink }} urlTransform={keepPhoneLinks} remarkPlugins={[linkContacts]} rehypePlugins={[keepCitationsTogether]}>
        {normalizeBulletMarkdown(text)}
      </Markdown>
    </div>
  );
}

function ShareButton({ scheme, className }: { scheme: Scheme; className?: string }) {
  const { t } = useLingui();
  const [status, setStatus] = useState<"idle" | "copied" | "failed">("idle");

  const flash = (next: "copied" | "failed") => {
    setStatus(next);
    setTimeout(() => setStatus("idle"), motionTimeout.shareStatusResetMs);
  };

  const handleShare = async () => {
    const url = typeof window !== "undefined" ? window.location.href : "";
    const shareData = {
      title: `${scheme.schemeName} - ${scheme.agency} | SchemesSG`,
      text: `
      ${scheme.schemeName} - ${scheme.agency} | Schemes.sg\n
      ${scheme.summary}\n
      Check out this scheme on SchemesSG`,
      url,
    };

    if (
      typeof navigator !== "undefined" &&
      typeof navigator.share === "function" &&
      (typeof navigator.canShare !== "function" ||
        navigator.canShare(shareData))
    ) {
      try {
        await navigator.share(shareData);
        track("scheme_shared", { share_outcome: "web_share" });
        return;
      } catch (err) {
        if ((err as DOMException)?.name === "AbortError") {
          track("scheme_shared", { share_outcome: "dismissed" });
          return;
        }
      }
    }

    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(url);
        flash("copied");
        track("scheme_shared", { share_outcome: "clipboard" });
        return;
      } catch (err) {
        console.error("Clipboard write failed:", err);
      }
    }

    flash("failed");
    track("scheme_shared", { share_outcome: "failed" });
  };

  const label = {
    idle: t({ message: "Share scheme", comment: "Button: share this scheme page" }),
    copied: t({ message: "Link copied", comment: "Share button: the link was copied to clipboard" }),
    failed: t({ message: "Copy failed, try again", comment: "Share button: the clipboard copy failed" }),
  }[status];
  const Icon = { idle: Share2, copied: Check, failed: AlertCircle }[status];

  return (
    <span className="relative inline-flex shrink-0">
      <button
        type="button"
        onClick={handleShare}
        aria-label={label}
        title={label}
        className={cn(
          "inline-flex size-12 shrink-0 items-center justify-center rounded-lg border border-(--schemes-ink)/20 bg-white text-(--schemes-blue-900) transition-colors hover:bg-(--schemes-blue-50)",
          focusRing,
          status === "failed" &&
            "border-(--schemes-status-alert-border) text-(--schemes-status-alert-text)",
          className,
        )}
      >
        <Icon size={18} strokeWidth={2} aria-hidden="true" />
      </button>
      <span role="status" className="pointer-events-none absolute bottom-full right-0 mb-2 whitespace-nowrap">
        {status !== "idle" && (
          <span className="block rounded-md bg-(--schemes-blue-900) px-3 py-1.5 text-sm font-semibold text-white">
            {label}
          </span>
        )}
      </span>
    </span>
  );
}

/** Names the site it opens, so people can judge it before they tap. */
function VisitWebsiteButton({ href, showSite = true, className }: { href: string; showSite?: boolean; className?: string }) {
  const site = showSite && siteOf(href);
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className={cn(
        productButtonSolidAmber,
        productButtonProminent,
        "text-base text-center no-underline hover:no-underline",
        focusRing,
        className,
      )}
    >
      <span className="min-w-0 leading-tight">
        <Trans comment="Button: open the scheme's official website in a new tab">
          Visit website
        </Trans>{" "}
        {site && (
          <span lang="en" className="block truncate text-xs font-normal leading-tight">
            {site}
          </span>
        )}{" "}
        <OpensInNewTab />
      </span>
      <ExternalLink size={16} strokeWidth={2} className="shrink-0" aria-hidden="true" />
    </a>
  );
}

/**
 * A label with its answer beside it. Links bring their own 44px of height on
 * touch screens. On phones a branch's links also need the full width.
 */
function Fact({ label, links, branch, children }: { label: ReactNode; links?: boolean; branch?: boolean; children: ReactNode }) {
  // Contacts sit under a heading of their own.
  const Label = links || branch ? "h3" : "h2";
  return (
    <section
      // Tamil labels are long single words, so they get more room, or their own line on narrow screens.
      className={cn(
        "grid-cols-[6.5rem_minmax(0,1fr)] items-baseline gap-x-4 py-2 not-[:lang(ta)]:grid lg:grid [&:lang(ta)]:grid-cols-[11rem_minmax(0,1fr)]",
        links && "py-0 lg:pointer-fine:py-2",
        branch && "max-sm:block! max-sm:pb-0 max-sm:not-first:pt-6",
      )}
    >
      <Label className="text-sm leading-relaxed text-(--schemes-muted)">{label}</Label>
      <div className="min-w-0 text-base leading-relaxed text-(--schemes-ink)">
        {children}
      </div>
    </section>
  );
}

const factHeading = cn(sectionHeading, "mb-2");

/** Long text under its own heading. */
function TextSection({ id, heading, text, children }: { id?: string; heading: ReactNode; text: string; children?: ReactNode }) {
  return (
    <section id={id} className="scroll-mt-20">
      <h2 className={factHeading}>{heading}</h2>
      <SchemeText text={text} />
      {children}
    </section>
  );
}

function OfficialWebsite({ href, children }: { href: string; children?: ReactNode }) {
  return href ? <TextLink href={href}>{children}</TextLink> : children;
}

/** On every scheme page, next to what people check before they apply. */
function DetailsCanChange({ link }: { link: string }) {
  return (
    // Chinese and Tamil have no italics: browsers only slant them, which is hard to read.
    <p className="mt-4 max-w-[68ch] text-sm leading-relaxed text-pretty text-(--schemes-muted) italic [&:is(:lang(zh),:lang(ta))]:not-italic">
      <Trans comment="Disclaimer in small print on every scheme page. The link opens the scheme's own website">
        Details can change. Check the{" "}
        <OfficialWebsite href={link}>official website</OfficialWebsite> for the
        latest.
      </Trans>
    </p>
  );
}

// Tags are stored capitalised. In a sentence only names keep the capital.
const PROPER_NOUN = /^(?:[A-Z]{2}|Chinese|Eurasian|Indian|Malay|Sikh)/;

function TagSentence({ tags }: { tags: string[] }) {
  const { i18n } = useLingui();
  return tags.map((tag, index) => {
    const { text, lang } = termLabel(i18n, tag);
    return (
      <Fragment key={tag}>
        {index > 0 && ", "}
        <span lang={lang} className={englishText}>
          {index === 0 || PROPER_NOUN.test(text)
            ? text
            : text.charAt(0).toLowerCase() + text.slice(1)}
        </span>
      </Fragment>
    );
  });
}

function ContactLink({
  href,
  external,
  icon: Icon,
  onClick,
  children,
}: {
  href: string;
  external?: boolean;
  icon: LucideIcon;
  onClick?: () => void;
  children: string;
}) {
  return (
    <a
      lang="en"
      href={href}
      onClick={onClick}
      {...(external && { target: "_blank", rel: "noopener noreferrer" })}
      className={cn(
        englishText,
        "flex min-h-11 items-center justify-between gap-4 font-semibold wrap-anywhere text-(--schemes-ink) no-underline transition-colors hover:text-(--schemes-blue-600) hover:no-underline lg:pointer-fine:mb-2 lg:pointer-fine:min-h-0 lg:pointer-fine:last:mb-0",
        focusRing,
      )}
    >
      {/* A long email breaks after the @, not in the middle of a word. */}
      <span>
        {children.split(/(?<=@)/).map((part, index) => (
          <Fragment key={index}>
            {index > 0 && <wbr />}
            {part}
          </Fragment>
        ))}
        {external && <> <OpensInNewTab /></>}
      </span>
      <Icon size={18} className="shrink-0 text-(--schemes-muted)" aria-hidden="true" />
    </a>
  );
}

function PhoneAndEmailLinks({ contact, only }: { contact: BranchContact; only?: "phone" | "email" }) {
  const ways = [
    { method: "phone", icon: Phone, values: contact.phones },
    { method: "email", icon: Mail, values: contact.emails },
  ] as const;
  return ways
    .filter(({ method }) => !only || method === only)
    .flatMap(({ method, icon, values }) =>
      (values ?? []).map((value) => (
        <ContactLink
          key={value}
          href={method === "phone" ? phoneHref(value) : `mailto:${value}`}
          icon={icon}
          onClick={() => track("agency_contact_click", { contact_method: method })}
        >
          {value}
        </ContactLink>
      )),
    );
}

/** No track() call: Enhanced Measurement already counts https clicks. */
function AddressLink({ contact, schemeName }: { contact: BranchContact; schemeName: string }) {
  if (!contact.address) return null;
  return (
    <ContactLink
      external
      icon={MapPin}
      href={`https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(`${schemeName} ${contact.address}`)}`}
    >
      {contact.address}
    </ContactLink>
  );
}

const isReachable = ({ phones, emails, address }: BranchContact) =>
  Boolean(phones?.length || emails?.length || address);

/** More branches than this go across the page instead of down one column. */
const MAX_STACKED_BRANCHES = 2;

function hasContactFacts({ contact, serviceArea }: Scheme) {
  return Boolean(serviceArea) || contact.some((one) => isReachable(one) || one.planningArea);
}

/** Records sometimes list the same branch twice. */
const reachableBranches = ({ contact }: Scheme) => [
  ...new Map(contact.filter(isReachable).map((one) => [JSON.stringify(one), one])).values(),
];

function ContactFacts({ scheme }: { scheme: Scheme }) {
  const reachable = reachableBranches(scheme);
  const areaOf = ({ planningArea }: BranchContact) =>
    planningArea && capitalize(planningArea.toLowerCase());
  // Where the scheme is. Several branches are named by their areas instead, which
  // leaves only the areas nobody can be reached in.
  const areas = new Set(
    scheme.contact
      .filter((contact) => reachable.length === 1 || !isReachable(contact))
      .map(areaOf)
      .filter(Boolean),
  );

  return (
    <section>
      {reachable.length > 0 && (
        <h2 className={cn(factHeading, "mb-1")}>
          <Trans comment="Section heading on a scheme page: phone, email and address">Contact details</Trans>
        </h2>
      )}
      <div className={cn(reachable.length > MAX_STACKED_BRANCHES && "md:grid md:grid-cols-2 md:gap-x-10 lg:gap-x-16")}>
        {reachable.length === 1 ? (
          <>
            {reachable[0].phones?.length ? (
              <Fact links label={<Trans comment="Row label on a scheme page: phone numbers">Phone</Trans>}>
                <PhoneAndEmailLinks contact={reachable[0]} only="phone" />
              </Fact>
            ) : null}
            {reachable[0].emails?.length ? (
              <Fact links label={<Trans comment="Row label on a scheme page: email addresses">Email</Trans>}>
                <PhoneAndEmailLinks contact={reachable[0]} only="email" />
              </Fact>
            ) : null}
            {reachable[0].address && (
              <Fact links label={<Trans comment="Row label on a scheme page: street address, opens a map">Address</Trans>}>
                <AddressLink contact={reachable[0]} schemeName={scheme.schemeName} />
              </Fact>
            )}
          </>
        ) : (
          // Several branches: each keeps its own phone, email and address.
          reachable.map((contact, index) => (
            <Fact
              key={index}
              branch
              label={
                areaOf(contact) ? (
                  <span lang="en">{areaOf(contact)}</span>
                ) : (
                  <Trans comment="Row label on a scheme page: contact details of a branch with no area">
                    Contact details
                  </Trans>
                )
              }
            >
              <PhoneAndEmailLinks contact={contact} />
              <AddressLink contact={contact} schemeName={scheme.schemeName} />
            </Fact>
          ))
        )}
        {areas.size > 0 && (
          <Fact label={<Trans comment="Row label on a scheme page: planning areas the scheme is in">Location</Trans>}>
            <span lang="en" className={englishText}>{[...areas].join(", ")}</span>
          </Fact>
        )}
        {scheme.serviceArea && (
          <Fact label={<Trans comment="Section label: geographic coverage">Service area</Trans>}>
            <span lang="en" className={englishText}>{scheme.serviceArea}</span>
          </Fact>
        )}
      </div>
    </section>
  );
}

/** Says so when we hold nothing, so a short page does not look broken and the next step is clear. */
function MissingFacts({ scheme }: { scheme: Scheme }) {
  const { t, i18n } = useLingui();
  const missing = [
    !scheme.eligibilityText &&
      t({ message: "who can apply", comment: "Item in the list of details a scheme page is missing, after the label 'Not listed yet'" }),
    !scheme.howToApply &&
      t({ message: "how to apply", comment: "Item in the list of details a scheme page is missing, after the label 'Not listed yet'" }),
    !scheme.contact.some(isReachable) &&
      t({ message: "contact details", comment: "Item in the list of details a scheme page is missing, after the label 'Not listed yet'" }),
  ].filter((item) => item !== false);
  if (missing.length === 0) return null;
  const list = new Intl.ListFormat(i18n.locale).format(missing);

  return (
    <Fact label={<Trans comment="Row label on a scheme page: details we do not have for this scheme">Not listed yet</Trans>}>
      <Trans comment="list names the missing details, e.g. 'who can apply and contact details'">
        Check the agency’s website for {list}.
      </Trans>
    </Fact>
  );
}

/** The scheme's name and its one button, once the header's own button has scrolled off the top. */
function PinnedTitle({ scheme }: { scheme: Scheme }) {
  return (
    <div className="absolute inset-x-0 top-0 border-b border-(--schemes-ink)/10 bg-(--tint-band)">
      <div className={cn(shell, "flex h-14 items-center justify-between gap-6")}>
        <p lang="en" className="truncate text-base font-semibold text-(--schemes-blue-900)">
          {scheme.schemeName}
        </p>
        <VisitWebsiteButton href={scheme.link} showSite={false} className="min-h-10 shrink-0 px-5 py-1.5" />
      </div>
    </div>
  );
}

/**
 * Takes a visitor's situation and searches with it on the home page, as the
 * landing page does. The scheme goes with it, so "similar to this but higher
 * subsidies" works. A chat already open in this tab carries on with it as the
 * next message, so nothing in it is lost.
 */
function SearchEntry({ schemeId, schemeName }: Pick<Scheme, "schemeId" | "schemeName">) {
  const { t } = useLingui();
  const router = useRouter();
  const { setMessages } = useChat();
  const [query, setQuery] = useState("");
  const boxRef = useRef<HTMLTextAreaElement>(null);
  // Six lines, then it scrolls.
  useAutoGrowTextarea(boxRef, query, { lineHeight: 24, collapsedMaxHeight: 144, expandedMaxHeight: 144 });
  const label = t({
    message: "Describe your situation",
    comment: "Placeholder and label of the search box at the end of a scheme page",
  });

  const search = () => {
    const text = query.trim();
    if (!text) {
      boxRef.current?.focus();
      return;
    }
    track("select_content", { content_type: "scheme_search_entry", item_id: schemeId });
    setMessages((messages) => [...messages, { type: "user", text, scheme: { id: schemeId, name: schemeName } }]);
    // A second press before the page changes finds nothing to send.
    setQuery("");
    router.push("/");
  };

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        search();
      }}
      className="mt-4 flex min-h-14 max-w-[40rem] items-end gap-3 rounded-[1.75rem] bg-white py-1.5 pl-5 pr-1.5 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-(--schemes-blue-600)"
    >
      <Search size={20} className="mt-3 shrink-0 self-start text-(--schemes-muted)" aria-hidden="true" />
      <textarea
        ref={boxRef}
        rows={1}
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onKeyDown={(event) => {
          // Enter also picks a word while typing Chinese, which must not search.
          if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
          event.preventDefault();
          search();
        }}
        aria-label={label}
        placeholder={label}
        className="my-2.5 min-h-6 min-w-0 flex-1 resize-none bg-transparent text-base leading-6 text-(--schemes-ink) outline-none placeholder:text-(--schemes-muted)"
      />
      <button
        type="submit"
        aria-label={t({ message: "Search", comment: "Button to submit the search query" })}
        className={cn("flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full bg-(--tint-text) text-white", focusRing)}
      >
        <ArrowRight size={20} aria-hidden="true" />
      </button>
    </form>
  );
}

/** Roughly how many lines a text takes in one of the two lower columns. */
const linesOf = (text: string) =>
  withoutCitations(text).split("\n").reduce((lines, line) => lines + Math.ceil(line.length / 55), 0);

type SchemeDetailProps = { scheme: Scheme } & SchemePageData;

export default function SchemeDetail({ scheme, look, similar, tags }: SchemeDetailProps) {
  const { t, i18n } = useLingui();
  const category = resolveSchemeCategory(scheme.schemeType);
  const mainType =
    scheme.schemeType.find((type) => getSchemeCategory(type)) ??
    scheme.schemeType[0];

  // Keyed on the scheme, so navigating between schemes in a session reports
  // each one once rather than only the first.
  useEffect(() => {
    track("view_item", {
      items: [
        {
          item_id: scheme.schemeId,
          item_name: scheme.schemeName,
          item_category: mainType,
        },
      ],
    });
  }, [scheme.schemeId, scheme.schemeName, mainType]);

  const actionsRef = useRef<HTMLDivElement>(null);
  const [actionsInView, setActionsInView] = useState(true);
  useEffect(() => {
    const actions = actionsRef.current;
    if (!actions) return;
    // Out of view below a short window is not reached yet, not scrolled away. The
    // buttons go under the menu, not the top of the window, so "top" is still positive.
    const observer = new IntersectionObserver(([entry]) =>
      setActionsInView(entry.isIntersecting || entry.boundingClientRect.top > window.innerHeight / 2),
    );
    observer.observe(actions);
    return () => observer.disconnect();
  }, []);

  const crumb = cn(
    "inline-flex min-h-11 items-center underline-offset-4 hover:underline",
    focusRing,
  );
  const hasName = Boolean(scheme.schemeName);

  const manyBranches = reachableBranches(scheme).length > MAX_STACKED_BRANCHES;
  const lastUpdated =
    scheme.lastUpdated &&
    new Intl.DateTimeFormat(i18n.locale, {
      month: "long",
      year: "numeric",
      timeZone: "Asia/Singapore",
    }).format(new Date(scheme.lastUpdated));
  // An unreachable website has its own notice at the top, which says the same.
  const canChange = scheme.status !== "inactive" && <DetailsCanChange link={scheme.link} />;
  const facts = [
    scheme.eligibilityText && (
      <TextSection
        key="who"
        heading={<Trans comment="Section heading on a scheme page: the eligibility rules">Who can apply</Trans>}
        text={scheme.eligibilityText}
      >
        {canChange}
      </TextSection>
    ),
    scheme.howToApply && (
      <TextSection
        key="how"
        id="how-to-apply"
        heading={<Trans comment="Section heading: instructions for applying">How to apply</Trans>}
        text={scheme.howToApply}
      >
        {!scheme.eligibilityText && canChange}
      </TextSection>
    ),
    !manyBranches && hasContactFacts(scheme) && (
      <ContactFacts key="contact" scheme={scheme} />
    ),
  ].filter(Boolean);
  const hasMore = facts.length > 0 || manyBranches;
  // Side by side from tablets up: the first on the left, whatever follows on the
  // right. Contacts go under "Who can apply" when that is clearly the shorter text.
  const contactsLeft =
    facts.length === 3 &&
    linesOf(scheme.howToApply) - linesOf(scheme.eligibilityText) >= 2;
  const place = (index: number) =>
    index === (contactsLeft ? 1 : 0)
      ? cn("md:row-span-2 md:row-start-1", index === 1 && "md:col-start-2")
      : !contactsLeft && "md:col-start-2";

  return (
    <div
      style={logoTint(look.hues)}
      className={cn(
        productPageShell,
        "relative bg-(--schemes-surface) max-lg:scroll-pb-16 motion-safe:scroll-smooth lg:scroll-pt-14",
      )}
    >
      <div className="sticky top-0 z-20 hidden h-0 lg:block">
        {scheme.link && !actionsInView && <PinnedTitle scheme={scheme} />}
      </div>

      <header className="overflow-hidden bg-(--tint-band)" style={{ background: headerGlow(look.hues) }}>
        <div className={cn(shell, "relative")}>
          {/* The half round behind every cover on the similar schemes shelf, here behind this one. */}
          <span
            aria-hidden="true"
            className={cn(
              styles.arch,
              "absolute bottom-0 right-1 h-[7.25rem] w-28 rounded-t-full bg-white/50 sm:right-4 lg:right-[6.5rem] lg:h-46 lg:w-60 xl:-right-2 xl:h-50 xl:w-88",
            )}
          />
          <nav
            aria-label={t({
              message: "Breadcrumb",
              comment: "Aria label for the breadcrumb navigation at the top of the scheme page",
            })}
            className="relative flex items-center gap-1 pt-1 text-sm text-(--tint-text) md:pt-3"
          >
            <Link href="/catalog" className={crumb}>
              <Trans comment="Breadcrumb: link to the main catalog page">
                Catalogue
              </Trans>
            </Link>
            {category && (
              <>
                <ChevronRight size={16} strokeWidth={2} aria-hidden="true" />
                <Link href={getCatalogCategoryPath(category)} className={crumb}>
                  {i18n._(CATEGORY_LABELS[category])}
                </Link>
              </>
            )}
          </nav>
          <div className={cn("relative flex items-end justify-between gap-4 pb-5 pt-3 lg:pb-9 lg:pt-12", columns)}>
            <div lang="en" className="min-w-0">
              <h1
                className={cn(
                  "font-(family-name:--font-head) font-semibold text-pretty wrap-break-word text-(--schemes-blue-900)",
                  scheme.schemeName.length > LONG_NAME
                    ? "text-2xl lg:text-3xl"
                    : "text-[1.75rem] lg:text-[2.5rem]",
                  "leading-[1.15] lg:leading-[1.15]",
                )}
              >
                {hasName ? scheme.schemeName : scheme.agency}
              </h1>
              {hasName && scheme.agency && scheme.agency !== scheme.schemeName && (
                <p className="mt-1.5 text-base text-(--tint-text) lg:text-lg">
                  {scheme.agency}
                </p>
              )}
            </div>
            <SchemeLogo
              agency={scheme.agency || scheme.schemeName}
              image={scheme.image}
              size="lg"
              onDark={look.onDark}
              className="lg:hidden"
            />
          </div>
        </div>
      </header>

      <div
        className={cn(shell, "flex flex-col", columns)}
      >
        {/* Below desktop only the tags are left of this column, and they come first. */}
        <aside className="lg:col-start-2 lg:row-start-1 lg:-mt-24 lg:pb-7">
          <div className="hidden lg:block">
            <SchemeLogo
              agency={scheme.agency || scheme.schemeName}
              image={scheme.image}
              size="hero"
              onDark={look.onDark}
            />
            <div ref={actionsRef} className="mt-5 flex gap-2">
              {scheme.link && (
                <VisitWebsiteButton href={scheme.link} className="flex-1 px-3 py-1.5" />
              )}
              <ShareButton scheme={scheme} className="h-auto min-h-12" />
            </div>
          </div>
          <SchemeTags
            tags={tags}
            hasSimilar={similar.length > 0}
            hasSteps={Boolean(scheme.howToApply)}
            className="pt-4 max-md:-mx-5 max-md:overflow-x-auto max-md:px-5 sm:max-md:-mx-8 sm:max-md:px-8 md:flex-wrap lg:pt-6"
          />
        </aside>

        <div className={cn("min-w-0 pb-5 pt-5 md:pb-7 lg:col-start-1 lg:row-start-1 lg:pt-8", !hasMore && "pb-12 md:pb-16")}>
          {scheme.status === "inactive" && (
            <StatusBanner
              variant="alert"
              title={t({
                message: "We couldn't reach this scheme's website",
                comment: "Alert banner title: the scheme's URL failed health check",
              })}
              className="mb-6"
            >
              <p>
                <Trans>
                  Its official link failed our last check, so the details below may
                  be out of date. Contact the agency to confirm before you apply.
                </Trans>
              </p>
            </StatusBanner>
          )}

          {i18n.locale !== "en" && (
            <p className="mb-4 text-sm text-(--schemes-muted)">
              <Trans comment="Shown only when the page is not in English. The link opens our chat with the scheme's name typed in. It answers in the visitor's language">
                Most of these details are in English. You can{" "}
                <Link href={`/#${new URLSearchParams({ search: scheme.schemeName })}`} target="_blank" rel="noopener noreferrer" className={cn("font-semibold text-(--schemes-blue-600) underline underline-offset-4", focusRing)}>
                  ask our chat
                </Link>{" "}
                about them in your language.
              </Trans>
            </p>
          )}

          {scheme.summary && (
            <p
              lang="en"
              className={cn(
                leadText,
                "max-w-[68ch] text-pretty",
                scheme.summary.length <= MAX_BOLD_SUMMARY && "font-semibold",
              )}
            >
              {scheme.summary}
            </p>
          )}
          {scheme.description && (
            <section className="mt-3">
              <h2 className="sr-only">
                <Trans comment="Heading for screen readers on a scheme page: the full description">Details</Trans>
              </h2>
              <SchemeText text={scheme.description} className={leadText} />
            </section>
          )}

          <div className={cn((scheme.summary || scheme.description) && [rule, "mt-6 pt-3"])}>
            {scheme.targetAudience.length > 0 && (
              <Fact
                label={t({
                  message: "Who it’s for",
                  comment: "Row label on a scheme page and filter label in the catalogue: the groups a scheme helps",
                })}
              >
                <TagSentence tags={scheme.targetAudience} />
              </Fact>
            )}
            {scheme.benefits.length > 0 && (
              <Fact label={<Trans comment="Row label on a scheme page: the kinds of help a scheme gives, as categories">Type of help</Trans>}>
                <TagSentence tags={scheme.benefits} />
              </Fact>
            )}
            {lastUpdated && (
              <Fact label={<Trans comment="Row label on a scheme page: month the scheme's record last changed">Last updated</Trans>}>
                {lastUpdated}
              </Fact>
            )}
            {facts.length === 0 && <MissingFacts scheme={scheme} />}
            {!scheme.eligibilityText && !scheme.howToApply && canChange}
          </div>
        </div>
      </div>

      {hasMore && (
        <div className={cn(shell, "flex flex-col gap-6 pb-12 md:pb-16")}>
          {facts.length > 0 && (
            <div className={cn(rule, "grid gap-x-10 gap-y-7 pt-5 md:grid-cols-2 md:grid-rows-[auto_1fr] md:pt-7 lg:gap-x-16")}>
              {facts.map((fact, index) => (
                <div key={index} className={cn("min-w-0", place(index))}>
                  {fact}
                </div>
              ))}
              <div className="min-w-0 empty:hidden md:col-start-2">
                <MissingFacts scheme={scheme} />
              </div>
            </div>
          )}
          {manyBranches && (
            <div className={cn(rule, "pt-5 md:pt-7")}>
              <ContactFacts scheme={scheme} />
            </div>
          )}
        </div>
      )}

      {similar.length > 0 && (
        <div className={cn(shell, "pb-16 md:pb-20")}>
          <SimilarSchemes schemes={similar} />
        </div>
      )}

      <section aria-labelledby="search-heading" className="bg-(--tint-band)" style={{ background: closingGlow(look.hues) }}>
        <div className={cn(shell, "py-12 md:py-14")}>
          <h2 id="search-heading" className={sectionHeading}>
            <Trans comment="Heading above the search box at the end of a scheme page, for people this scheme does not suit">
              Not quite right for you?
            </Trans>
          </h2>
          <SearchEntry schemeId={scheme.schemeId} schemeName={scheme.schemeName} />
        </div>
      </section>

      <div className={cn(shell, "py-5")}>
        <FeedbackPrompt
          variant="correction"
          schemeId={scheme.schemeId}
          schemeName={scheme.schemeName}
        />
      </div>

      <CompactFooter className="max-lg:pb-16" />

      {/* 53px, so with the navbar it stays under a fifth of an 844px screen. */}
      <div className="fixed inset-x-0 bottom-0 z-30 flex justify-end gap-2 border-t border-(--schemes-ink)/15 bg-white px-4 pb-[max(0.25rem,env(safe-area-inset-bottom))] pt-1 md:justify-center lg:hidden">
        {scheme.link && (
          <VisitWebsiteButton href={scheme.link} className="min-h-11 flex-1 py-1 md:max-w-[28rem]" />
        )}
        <ShareButton scheme={scheme} className="size-11" />
      </div>
    </div>
  );
}
