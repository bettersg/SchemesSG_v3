"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Skeleton } from "@heroui/react";
import { Trans, useLingui } from "@lingui/react/macro";
import { Body, Headline, Title } from "@/components/ui/typography";
import StatusBanner from "@/components/feedback/status-banner";
import { useLanguage, type Locale } from "@/lib/landing-i18n";
import {
  productButtonCompact,
  productButtonDefault,
  productButtonOutlineNeutral,
} from "@/lib/design-system/product-styles";
import {
  SCHEME_CATEGORIES,
  getSchemeCategoryChipClassName,
  resolveSchemeCategory,
  type SchemeCategory,
} from "@/lib/design-system/categories";
import { CATEGORY_LABELS } from "@/lib/design-system/category-labels";
import { cn } from "@/lib/utils";
import {
  getWhatsNew,
  markWhatsNewCaughtUp,
  type NewScheme,
  type WhatsNew,
  type WhatsNewEntry,
} from "@/lib/whats-new";

const DATE_LOCALES: Record<Locale, string> = {
  en: "en-SG",
  zh: "zh-Hans-SG",
  ms: "ms-SG",
  ta: "ta-SG",
};

// Enough to scan; earlier releases open on request so the page stays short.
const RELEASES_PREVIEW = 3;

const LINK =
  "font-medium text-(--schemes-blue-600) underline decoration-1 underline-offset-2 hover:decoration-2";

const FOCUS =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--schemes-blue-400)";

type State =
  | { status: "loading" }
  | { status: "error" }
  | { status: "ready"; data: WhatsNew };

export default function WhatsNewPageContent() {
  const { locale } = useLanguage();
  const [state, setState] = useState<State>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let live = true;
    getWhatsNew().then(
      (data) => {
        if (!live) return;
        markWhatsNewCaughtUp(data);
        setState({ status: "ready", data });
      },
      () => live && setState({ status: "error" }),
    );
    return () => {
      live = false;
    };
  }, [attempt]);

  const formatDate = (iso: string) =>
    new Intl.DateTimeFormat(DATE_LOCALES[locale], {
      day: "numeric",
      month: "short",
      year: "numeric",
      // Singapore dates for everyone, matching when the jobs actually ran.
      timeZone: "Asia/Singapore",
    }).format(new Date(iso));

  return (
    <div className="bg-(--schemes-bg)">
      <div className="mx-auto w-full max-w-[75ch] px-4 pt-nav pb-20 sm:px-8">
        <header className="pt-8 pb-6">
          <Headline as="h1" className="text-3xl sm:text-[2.25rem]">
            <Trans comment="What's new page heading">What&apos;s new</Trans>
          </Headline>
          <Body className="mt-2 text-base text-(--schemes-muted)">
            <Trans comment="What's new page intro">
              Schemes we added recently, and what changed on the site. This page
              updates every day.
            </Trans>
          </Body>
        </header>

        {state.status === "error" ? (
          <StatusBanner variant="alert" className="mb-10">
            <p>
              <Trans comment="What's new page: the updates could not be loaded">
                We couldn&apos;t load the latest updates. Check your connection
                and try again.
              </Trans>
            </p>
            <button
              type="button"
              onClick={() => {
                setState({ status: "loading" });
                setAttempt((n) => n + 1);
              }}
              className={cn(
                productButtonOutlineNeutral,
                productButtonCompact,
                "mt-3 cursor-pointer",
                FOCUS,
              )}
            >
              <Trans comment="Button: load the What's new page again">
                Try again
              </Trans>
            </button>
          </StatusBanner>
        ) : (
          <>
            <NewSchemes state={state} formatDate={formatDate} />
            <AppUpdates state={state} formatDate={formatDate} locale={locale} />
          </>
        )}
      </div>
    </div>
  );
}

type SectionProps = {
  state: Exclude<State, { status: "error" }>;
  formatDate: (iso: string) => string;
};

// Each scheme sits under its first recognised category, so the counts add up.
function byCategory(schemes: NewScheme[]) {
  const groups = new Map<SchemeCategory | "other", NewScheme[]>();
  for (const scheme of schemes) {
    const key = resolveSchemeCategory(scheme.scheme_type ?? []) ?? "other";
    groups.set(key, [...(groups.get(key) ?? []), scheme]);
  }
  return [...SCHEME_CATEGORIES, "other" as const]
    .filter((key) => groups.has(key))
    .map((key) => ({ key, schemes: groups.get(key) ?? [] }));
}

function NewSchemes({ state, formatDate }: SectionProps) {
  const { i18n, t } = useLingui();
  const schemes = state.status === "ready" ? state.data.new_schemes : [];
  const updatedAt =
    state.status === "ready" ? state.data.schemes_updated_at : undefined;
  const updatedDate = updatedAt ? formatDate(updatedAt) : "";

  // One row per reindex run (the backend sends them newest first), so the
  // dates show the weekly rhythm of additions.
  const byDate = new Map<string, NewScheme[]>();
  for (const scheme of schemes) {
    const day = formatDate(scheme.added_on ?? scheme.created_at);
    byDate.set(day, [...(byDate.get(day) ?? []), scheme]);
  }

  return (
    <section
      aria-labelledby="new-schemes"
      aria-busy={state.status === "loading"}
      className="border-t border-(--schemes-border) py-8"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
        <Headline as="h2" id="new-schemes" className="text-xl sm:text-2xl">
          <Trans comment="What's new page section heading">New schemes</Trans>
        </Headline>
        {updatedAt && (
          <Body className="text-(--schemes-muted)">
            <Trans comment="What's new page: when the scheme search index last refreshed; date is like 1 Dec 2026">
              Last updated {updatedDate}
            </Trans>
          </Body>
        )}
      </div>

      {state.status === "loading" ? (
        <RowsSkeleton />
      ) : byDate.size === 0 ? (
        <Body className="mt-4 text-base">
          <Trans comment="What's new page: no schemes were added recently">
            No new schemes in the last 30 days.{" "}
            <Link href="/catalog" className={LINK}>
              Browse every scheme
            </Link>
          </Trans>
        </Body>
      ) : (
        <ol className="mt-4 divide-y divide-(--schemes-border-neutral) border-y border-(--schemes-border-neutral)">
          {[...byDate].map(([day, daySchemes]) => (
            <li
              key={day}
              className="py-4 sm:grid sm:grid-cols-[9rem_minmax(0,1fr)] sm:gap-x-8"
            >
              <time
                dateTime={daySchemes[0].added_on ?? daySchemes[0].created_at}
                className="block text-sm font-semibold text-(--schemes-ink-soft) tabular-nums sm:pt-0.5 sm:font-medium sm:text-(--schemes-muted)"
              >
                {day}
              </time>
              <ul className="mt-2 space-y-3 sm:mt-0">
                {byCategory(daySchemes).map(({ key, schemes: group }) => (
                  <li key={key}>
                    <h3 className="flex items-center gap-2">
                      <span
                        className={
                          key === "other"
                            ? "inline-flex whitespace-nowrap rounded-full border border-(--schemes-border-neutral) bg-(--schemes-surface) px-2.5 py-0.5 text-xs font-semibold text-(--schemes-ink-soft)"
                            : getSchemeCategoryChipClassName(
                                key,
                                "px-2.5 py-0.5 text-xs",
                              )
                        }
                      >
                        {key === "other"
                          ? t({
                              message: "Other",
                              comment:
                                "What's new page: group for new schemes with no category",
                            })
                          : i18n._(CATEGORY_LABELS[key])}
                      </span>
                      {/* The list below already tells screen readers how many. */}
                      <span
                        aria-hidden="true"
                        className="text-sm text-(--schemes-muted) tabular-nums"
                      >
                        {group.length}
                      </span>
                    </h3>
                    {/* Inline, comma-separated: reads like a sentence and wraps cleanly. */}
                    <ul className="mt-1 text-sm leading-[1.7] text-(--schemes-muted) [&>li]:inline">
                      {group.map((scheme, i) => (
                        <li key={scheme.scheme_id} lang="en">
                          <Link
                            href={`/schemes/${scheme.scheme_id}`}
                            title={scheme.summary}
                            className={cn(
                              "rounded-sm font-medium text-(--schemes-blue-900) underline-offset-2 hover:text-(--schemes-blue-600) hover:underline",
                              FOCUS,
                            )}
                          >
                            {scheme.scheme}
                          </Link>
                          {i < group.length - 1 && ", "}
                        </li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function AppUpdates({
  state,
  formatDate,
  locale,
}: SectionProps & { locale: Locale }) {
  const [showAll, setShowAll] = useState(false);
  const updates = state.status === "ready" ? state.data.updates : [];
  // An untranslated entry falls back to English, marked so it keeps English type sizes.
  const localized = (text: WhatsNewEntry["title"]) =>
    text[locale]
      ? { children: text[locale] }
      : { children: text.en ?? "", lang: "en" };

  return (
    <section
      aria-labelledby="app-updates"
      aria-busy={state.status === "loading"}
      className="border-t border-(--schemes-border) py-8"
    >
      <Headline as="h2" id="app-updates" className="text-xl sm:text-2xl">
        <Trans comment="What's new page section heading: changes to the website">
          Site updates
        </Trans>
      </Headline>

      {state.status === "loading" ? (
        <RowsSkeleton />
      ) : updates.length === 0 ? (
        <Body className="mt-4 text-base">
          <Trans comment="What's new page: no website changes are listed yet">
            No updates to show yet.
          </Trans>
        </Body>
      ) : (
        <>
          <ol
            id="site-updates-list"
            className="mt-4 divide-y divide-(--schemes-border-neutral) border-y border-(--schemes-border-neutral)"
          >
            {(showAll ? updates : updates.slice(0, RELEASES_PREVIEW)).map(
              (update) => (
                <li
                  key={update.tag}
                  className="py-5 sm:grid sm:grid-cols-[9rem_minmax(0,1fr)] sm:gap-x-8"
                >
                  <time
                    dateTime={update.published_at}
                    className="block text-sm font-semibold text-(--schemes-ink-soft) tabular-nums sm:pt-0.5 sm:font-medium sm:text-(--schemes-muted)"
                  >
                    {formatDate(update.published_at)}
                  </time>
                  <ul className="mt-2 space-y-4 sm:mt-0">
                    {update.entries.map((entry, i) => (
                      <li key={i}>
                        {/* The kind is metadata, so it trails the title the way a date would. */}
                        <div className="flex items-baseline justify-between gap-x-4">
                          <Title
                            as="h3"
                            className="text-base"
                            {...localized(entry.title)}
                          />
                          <KindLabel kind={entry.kind} />
                        </div>
                        <Body
                          className="mt-0.5 max-w-[65ch] leading-[1.6]"
                          {...localized(entry.body)}
                        />
                      </li>
                    ))}
                  </ul>
                </li>
              ),
            )}
          </ol>
          {updates.length > RELEASES_PREVIEW && (
            <ShowMoreButton
              expanded={showAll}
              controls="site-updates-list"
              onToggle={() => setShowAll((open) => !open)}
            >
              {showAll ? (
                <Trans comment="What's new page: collapse the new schemes list">
                  Show fewer
                </Trans>
              ) : (
                <Trans comment="What's new page: show older site updates">
                  Show earlier updates
                </Trans>
              )}
            </ShowMoreButton>
          )}
        </>
      )}
    </section>
  );
}

function ShowMoreButton({
  expanded,
  controls,
  onToggle,
  children,
}: {
  expanded: boolean;
  controls: string;
  onToggle: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      aria-expanded={expanded}
      aria-controls={controls}
      onClick={onToggle}
      className={cn(
        productButtonOutlineNeutral,
        productButtonDefault,
        "mt-4 cursor-pointer",
        FOCUS,
      )}
    >
      {children}
    </button>
  );
}

function KindLabel({ kind }: { kind: WhatsNewEntry["kind"] }) {
  const { t } = useLingui();
  const label = {
    new: t({
      message: "New",
      comment: "What's new page: label on a new feature",
    }),
    improved: t({
      message: "Improved",
      comment: "What's new page: label on an improvement",
    }),
    fixed: t({
      message: "Fixed",
      comment: "What's new page: label on a fixed problem",
    }),
  }[kind];

  return (
    <span className="shrink-0 text-xs font-medium text-(--schemes-muted)">
      {label}
    </span>
  );
}

function RowsSkeleton() {
  return (
    <div className="mt-4 space-y-5" aria-hidden="true">
      {[0, 1, 2].map((row) => (
        <div key={row} className="space-y-2">
          <Skeleton className="h-4 w-3/5 rounded-full" />
          <Skeleton className="h-3 w-2/5 rounded-full" />
        </div>
      ))}
    </div>
  );
}
