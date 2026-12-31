"use client";

import { ArrowUpRight, ChevronRight } from "lucide-react";
import { Separator } from "@heroui/react";
import Image from "next/image";
import Link from "next/link";
import { cssTransition } from "@/lib/design-system/motion";
import type { MessageDescriptor } from "@lingui/core";
import { Trans, useLingui } from "@lingui/react/macro";
import { CATALOG_CATEGORY_OPTIONS } from "@/lib/design-system/categories";
import { CATEGORY_LABELS } from "@/lib/design-system/category-labels";
import { getCatalogCategoryPath } from "@/lib/catalog-seo";
import { cn } from "@/lib/utils";

/**
 * A plain link for an address with a section in it. Next ignores a second click
 * on one, after the reader has scrolled away.
 */
function FooterLink(props: { href: string; className: string; children: React.ReactNode }) {
  return props.href.includes("#") ? <a {...props} /> : <Link {...props} />;
}

function FooterLinkColumn({
  heading,
  links,
}: {
  heading: React.ReactNode;
  links: { label: React.ReactNode; href: string; comingSoon?: boolean }[];
}) {
  return (
    <div>
      <h2 className="text-xs font-semibold uppercase tracking-wider text-neutral-300 mb-4">
        {heading}
      </h2>
      <ul className="space-y-3 break-words">
        {links.map((link, index) => (
          <li key={index}>
            {link.comingSoon ? (
              <span className="text-sm text-neutral-400 flex flex-wrap items-center gap-2">
                {link.label}
                <span className="text-[10px] tracking-wider font-medium text-neutral-400 bg-neutral-800 rounded-full px-2 py-0.5">
                  <Trans comment="Badge shown on footer links that are not yet available">
                    Coming soon
                  </Trans>
                </span>
              </span>
            ) : (
              <FooterLink
                href={link.href}
                className="text-sm hover:text-white transition-colors cursor-pointer"
              >
                {link.label}
              </FooterLink>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * Every category route, so each page carries server-rendered links into the
 * catalog.
 */
function getSchemesLinks(label: (descriptor: MessageDescriptor) => string) {
  const categoryLinks = CATALOG_CATEGORY_OPTIONS.filter(
    (cat) => cat !== "All",
  ).map((cat) => ({
    label: label(CATEGORY_LABELS[cat]),
    href: getCatalogCategoryPath(cat),
  }));
  return [
    ...categoryLinks,
    { label: label(CATEGORY_LABELS.All), href: "/catalog" },
  ];
}

function useFooterLinks() {
  const { i18n } = useLingui();
  const schemesLinks = getSchemesLinks((d) => i18n._(d));

  const productLinks = [
    { label: <Trans comment="Footer link">Search</Trans>, href: "/" },
    { label: <Trans comment="Footer link">Features</Trans>, href: "/about#features" },
    { label: <Trans comment="Footer link">FAQ</Trans>, href: "/about#faq" },
  ];

  const resourceLinks = [
    { label: <Trans comment="Footer link">About</Trans>, href: "/about" },
    {
      label: <Trans comment="Footer link to the page listing new schemes and site updates">What&apos;s new</Trans>,
      href: "/whats-new",
    },
    {
      label: <Trans comment="Footer link">Contribute</Trans>,
      href: "/contribute",
    },
    { label: <Trans comment="Footer link">Feedback</Trans>, href: "/feedback" },
    {
      label: <Trans comment="Footer link">Developers</Trans>,
      href: "/developers",
    },
    {
      label: <Trans comment="Footer link">Sitemap</Trans>,
      href: "/sitemap.xml",
    },
    {
      label: <Trans comment="Footer link">Contact</Trans>,
      href: "#",
      comingSoon: true,
    },
  ];

  const legalLinks = [
    {
      label: <Trans comment="Footer link">Privacy Policy</Trans>,
      href: "/privacy",
    },
    {
      label: <Trans comment="Footer link">Terms of Service</Trans>,
      href: "/terms",
    },
  ];

  return { schemesLinks, productLinks, resourceLinks, legalLinks };
}

/**
 * A page cached last year, or a server still on UTC, can disagree with the
 * browser about the year. Keep the served one: a mismatch makes React rebuild
 * the whole page, which can lose a tap (#622).
 */
function Copyright() {
  const year = new Date().getFullYear();
  return (
    <span suppressHydrationWarning>
      <Trans comment="Footer copyright notice with year placeholder">
        © {year} Schemes.sg. All rights reserved.
      </Trans>
    </span>
  );
}

/**
 * For scheme pages, where people are reading. The same links as the full
 * footer in a fraction of the height. Category links stay in the HTML at every
 * width for search engines (#447); phones fold them away.
 */
export function CompactFooter({ className }: { className?: string }) {
  const { t } = useLingui();
  const { schemesLinks, productLinks, resourceLinks, legalLinks } =
    useFooterLinks();
  const list = (links: { label: React.ReactNode; href: string; comingSoon?: boolean }[]) => (
    <ul className="flex flex-wrap gap-x-5">
      {links
        .filter((link) => !link.comingSoon)
        .map((link) => (
          <li key={link.href}>
            <FooterLink
              href={link.href}
              className="inline-flex min-h-11 items-center underline-offset-4 hover:text-(--schemes-blue-600) hover:underline focus-visible:outline-2 focus-visible:outline-(--schemes-blue-600) lg:pointer-fine:min-h-7"
            >
              {link.label}
            </FooterLink>
          </li>
        ))}
    </ul>
  );
  const categoriesLabel = t({
    message: "Browse by category",
    comment: "Footer: heading that opens the list of scheme categories",
  });

  return (
    <footer
      className={cn("bg-(--schemes-surface) text-sm text-(--schemes-muted)", className)}
    >
      <div className="mx-auto w-full max-w-[68rem] px-5 pb-5 sm:px-8 md:pb-6">
        <div className="border-t border-(--schemes-ink)/15 pt-1 md:pt-3">
          <details className="group md:hidden">
            <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between font-semibold text-(--schemes-ink) focus-visible:outline-2 focus-visible:outline-(--schemes-blue-600) [&::-webkit-details-marker]:hidden">
              {categoriesLabel}
              <ChevronRight size={18} aria-hidden="true" className="group-open:rotate-90" />
            </summary>
            {list(schemesLinks)}
          </details>
          <nav aria-label={categoriesLabel} className="hidden md:block">
            {list(schemesLinks)}
          </nav>
          {list([...productLinks, ...resourceLinks, ...legalLinks])}
          <p className="mt-2">
            <Copyright />{" "}
            <a href="https://better.sg" target="_blank" rel="noopener noreferrer" className="inline-flex min-h-11 items-center underline underline-offset-4 lg:pointer-fine:min-h-0">
              better.sg
            </a>
          </p>
        </div>
      </div>
    </footer>
  );
}

export function Footer() {
  const { schemesLinks, productLinks, resourceLinks, legalLinks } =
    useFooterLinks();

  return (
    <footer className="bg-neutral-950 text-neutral-400 py-16 px-6">
      <div className="mx-auto max-w-7xl">
        <div className="grid grid-cols-2 gap-x-6 gap-y-12 md:grid-cols-5 md:gap-12">
          <div className="col-span-2 md:col-span-1">
            <a
              href="/"
              className="flex items-center gap-2 font-serif text-xl tracking-tight"
            >
              <Image
                src="/logo.svg"
                alt=""
                width={28}
                height={28}
                className="h-7 w-7"
              />
              <span className="text-white font-bold">Schemes</span>
              <span className="text-neutral-400 -ml-1">.sg</span>
            </a>
            <p className="mt-4 text-sm leading-relaxed text-neutral-400">
              <Trans comment="Footer tagline">
                Making social assistance accessible for everyone.
              </Trans>
            </p>
          </div>

          <FooterLinkColumn
            heading={<Trans comment="Footer column heading">Schemes</Trans>}
            links={schemesLinks}
          />
          <FooterLinkColumn
            heading={<Trans comment="Footer column heading">Product</Trans>}
            links={productLinks}
          />
          <FooterLinkColumn
            heading={<Trans comment="Footer column heading">Resources</Trans>}
            links={resourceLinks}
          />
          <FooterLinkColumn
            heading={<Trans comment="Footer column heading">Legal</Trans>}
            links={legalLinks}
          />
        </div>

        <Separator className="my-10 bg-neutral-800" />

        <div className="flex justify-center mb-6">
          <a
            href="https://better.sg"
            target="_blank"
            rel="noopener noreferrer"
            className={`${cssTransition.colorsState} inline-flex max-w-full flex-wrap items-center justify-center gap-x-3 gap-y-1 rounded-full bg-neutral-900 border border-neutral-800 px-4 py-1.5 text-xs text-neutral-400 hover:border-neutral-700 hover:text-neutral-300 cursor-pointer`}
          >
            <span className="leading-none">
              <Trans comment="Footer banner, followed by the better.sg logo image: the sentence must end where the logo starts">
                Built by volunteers at
              </Trans>
            </span>
            <Image
              src="/landing/featured/bettersg-logo.svg"
              alt="better.sg"
              width={64}
              height={14}
              className="-mx-1.5 h-3.5 w-auto translate-y-[1px] brightness-0 invert"
            />
            <span className="h-3 w-px bg-neutral-700 shrink-0" />
            <span className="font-medium text-neutral-300 leading-none flex items-center gap-1">
              <Trans comment="Footer link to better.sg">Get involved</Trans>{" "}
              <ArrowUpRight className="h-3 w-3" />
            </span>
          </a>
        </div>

        <div className="flex flex-col items-center justify-between gap-4 text-xs text-neutral-400 sm:flex-row">
          <p>
            <Copyright />
          </p>
          <p>
            <Trans comment="Footer location text">
              Made with care in Singapore
            </Trans>
          </p>
        </div>
      </div>
    </footer>
  );
}
