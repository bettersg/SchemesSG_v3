"use client";
import { useChat } from "@/providers";
import clsx from "clsx";
import SchemeCard from "../schemes/scheme-card";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ScrollShadow, Skeleton } from "@heroui/react";
import { Phone, SearchX } from "lucide-react";
import { productCard } from "@/lib/design-system/product-styles";
import { FilterObjType } from "@/types/types";
import SchemesFilter from "../schemes/schemes-filter";
import { filterSchemes } from "@/lib/scheme-filters";
import NewChatButton from "./new-chat-button";
import { StatusTextShimmer } from "./status-text-shimmer";
import { motion, useReducedMotion } from "framer-motion";
import {
  motionPreset,
  stagger,
  staggerLimit,
  transition,
} from "@/lib/design-system/motion";
import { useLingui, Plural, Trans } from "@lingui/react/macro";
import type { CrisisLine } from "@/lib/schemes";

// Reveal cards progressively so a large result set (e.g. 193 schemes) doesn't
// mount every card at once. All schemes are already client-side; this is purely
// a rendering window, not a network page.
const PAGE_SIZE = 30;

function EmptySchemesState({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div className="flex flex-1 items-center justify-center px-4 py-8">
      <div className="w-full max-w-sm rounded-xl border border-(--schemes-status-info-border) bg-(--schemes-status-info-bg) p-5 text-center">
        <div className="mx-auto mb-3 flex size-10 items-center justify-center rounded-full bg-white text-(--schemes-status-info-text)">
          <SearchX size={20} strokeWidth={2} />
        </div>
        <h3 className="text-sm font-semibold text-(--schemes-blue-900)">
          {title}
        </h3>
        <p className="mt-1 text-xs leading-5 text-(--schemes-muted)">
          {description}
        </p>
      </div>
    </div>
  );
}

// Pinned between the header and the cards, outside the scroll area, so it stays
// visible while results load, when none are found, and while scrolling.
function CrisisLinesBlock({ lines }: { lines: CrisisLine[] }) {
  return (
    <section
      aria-labelledby="crisis-lines-heading"
      className="mx-3 mt-3 shrink-0 rounded-xl border border-(--schemes-status-alert-border) bg-(--schemes-status-alert-bg) p-3 text-(--schemes-status-alert-text)"
    >
      <h2 id="crisis-lines-heading" className="text-sm font-semibold">
        <Trans comment="Heading of the crisis helplines pinned above the scheme results">
          Help is available now
        </Trans>
      </h2>
      <p className="mt-0.5 text-xs leading-5">
        <Trans comment="Line under the crisis helplines heading">
          If you or someone else is in immediate danger, call 999 or 995.
        </Trans>
      </p>
      <ul className="mt-2 grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2">
        {lines.map((line) => (
          <li key={line.phone}>
            <a
              href={`tel:${line.phone.replace(/[^\d+]/g, "")}`}
              className="inline-flex items-center gap-1.5 text-sm underline-offset-2 hover:underline"
            >
              <Phone size={14} strokeWidth={2} aria-hidden="true" className="shrink-0" />
              <span>
                {line.name}: <span className="font-semibold">{line.phone}</span>
              </span>
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}

// Placeholder cards shown while the agent works, mirroring the real result-card
// grid and anatomy (logo + title/agency, two description lines, a chip). Reads
// as a faithful preview of the incoming list rather than a generic spinner.
function SchemesListSkeleton() {
  const { t } = useLingui();
  return (
    <div
      aria-label={t({ message: "Finding schemes", comment: "Loading state aria label while searching for schemes" })}
      className="flex-1 overflow-hidden p-3"
    >
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        {Array.from({ length: 6 }).map((_, index) => (
          <div
            key={index}
            className={clsx(productCard, "flex min-h-[148px] flex-col p-4")}
          >
            <div className="mb-3 flex items-start gap-3">
              <Skeleton className="size-10 shrink-0 rounded-lg" />
              <div className="flex min-w-0 flex-1 flex-col gap-2">
                <Skeleton className="h-3.5 w-4/5 rounded-full" />
                <Skeleton className="h-3 w-1/2 rounded-full" />
              </div>
            </div>
            <div className="flex flex-col gap-2">
              <Skeleton className="h-3 w-full rounded-full" />
              <Skeleton className="h-3 w-11/12 rounded-full" />
            </div>
            <Skeleton className="mt-auto h-5 w-20 rounded-full" />
          </div>
        ))}
      </div>
    </div>
  );
}

interface SchemesListProps {
  isGenerating?: boolean;
  handleNewChat?: () => void;
  className?: string;
  crisisLines?: CrisisLine[];
}

export default function SchemesList({
  isGenerating = false,
  handleNewChat,
  className,
  crisisLines = [],
}: SchemesListProps) {
  const { schemes } = useChat();
  const { t } = useLingui();
  const reduceMotion = useReducedMotion();
  const previousSchemeSignatureRef = useRef("");
  const [cardAnimationVersion, setCardAnimationVersion] = useState(0);
  const [filterObj, setFilterObj] = useState<FilterObjType>({});
  const [selectedLocations, setSelectedLocations] = useState<Set<string>>(
    new Set(),
  );
  const [selectedAgencies, setSelectedAgencies] = useState<Set<string>>(
    new Set(),
  );
  const resetFilters = () => {
    setSelectedLocations(new Set());
    setSelectedAgencies(new Set());
    setFilterObj({});
  };
  const filteredSchemes = useMemo(
    () => filterSchemes(schemes, filterObj),
    [schemes, filterObj],
  );
  const schemeSignature = useMemo(
    () => schemes.map((scheme) => scheme.schemeId).join("|"),
    [schemes],
  );
  const hasActiveFilters =
    selectedLocations.size > 0 || selectedAgencies.size > 0;

  // Progressive reveal window over the *filtered* list. Reset to the first page
  // whenever the list identity changes — which happens both on a new agent
  // search (schemes replaced) and on a client filter toggle (filterObj changed),
  // since filteredSchemes is memoized on [schemes, filterObj].
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE);
  const lastListRef = useRef(filteredSchemes);
  if (lastListRef.current !== filteredSchemes) {
    // Render-phase reset (React's "adjust state on prop change" pattern): clamps
    // back to the first page before this render commits, so a new large result
    // set never flashes the old, larger visibleCount.
    lastListRef.current = filteredSchemes;
    setVisibleCount(PAGE_SIZE);
  }
  const visibleSchemes = useMemo(
    () => filteredSchemes.slice(0, visibleCount),
    [filteredSchemes, visibleCount],
  );
  const hasMore = visibleCount < filteredSchemes.length;

  const scrollRef = useRef<HTMLDivElement>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);

  // On a new list (new search or filter change), scroll back to the top before
  // paint. Without this, a previously deep-scrolled position would leave the
  // sentinel in view and auto-reveal an extra page, stranding the user mid-list
  // instead of at the top of the fresh results. Layout effect avoids a flash.
  useLayoutEffect(() => {
    scrollRef.current?.scrollTo({ top: 0 });
  }, [filteredSchemes]);

  // Reveal the next page when the sentinel nears the bottom of the scroll area.
  useEffect(() => {
    if (!hasMore) return;
    const root = scrollRef.current;
    const sentinel = sentinelRef.current;
    if (!root || !sentinel) return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) {
          setVisibleCount((count) => count + PAGE_SIZE);
        }
      },
      { root, rootMargin: "0px 0px 200px 0px" },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [hasMore, filteredSchemes]);

  useEffect(() => {
    if (
      !schemeSignature ||
      previousSchemeSignatureRef.current === schemeSignature
    ) {
      previousSchemeSignatureRef.current = schemeSignature;
      return;
    }

    previousSchemeSignatureRef.current = schemeSignature;
    setCardAnimationVersion((version) => version + 1);
  }, [schemeSignature]);

  return (
    <div
      className={clsx(
        "h-full w-full max-w-3xl flex-1 border-l border-(--schemes-border) bg-white",
        "flex flex-col overflow-hidden",
        className,
      )}
    >
      {/* Header: the count sits beside the filter chips, which wrap onto a
          second line when the language needs the room. */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-x-3 gap-y-1.5 border-b border-(--schemes-border) px-4 py-2">
        <div
          role="status"
          aria-live="polite"
          className="min-w-0 text-sm font-semibold text-(--schemes-blue-600)"
        >
          {isGenerating ? (
            <StatusTextShimmer>{t({ message: "Finding the best schemes...", comment: "Status text while the AI searches for schemes" })}</StatusTextShimmer>
          ) : (
            <Plural
              value={filteredSchemes.length}
              one="# scheme found"
              other="# schemes found"
            />
          )}
        </div>
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          {!isGenerating && schemes.length > 0 && (
            <SchemesFilter
              schemes={schemes}
              setFilterObj={setFilterObj}
              selectedLocations={selectedLocations}
              setSelectedLocations={setSelectedLocations}
              selectedAgencies={selectedAgencies}
              setSelectedAgencies={setSelectedAgencies}
              resetFilters={resetFilters}
            />
          )}
          {handleNewChat && (
            <div className="hidden items-center gap-2 md:flex">
              {/* Divider separates the session reset from the filter pills so
                  "New chat" doesn't read as a third filter. */}
              {!isGenerating && schemes.length > 0 && (
                <span
                  aria-hidden="true"
                  className="h-5 w-px bg-(--schemes-border-neutral)"
                />
              )}
              <NewChatButton onPress={handleNewChat} />
            </div>
          )}
        </div>
      </div>

      {crisisLines.length > 0 && <CrisisLinesBlock lines={crisisLines} />}

      {/* Scrollable list */}
      {isGenerating ? (
        <SchemesListSkeleton />
      ) : schemes.length === 0 ? (
        <EmptySchemesState
          title={t({ message: "No schemes found", comment: "Empty state heading when search returns no results" })}
          description={t({ message: "Try asking with a broader need, fewer conditions, or a different support area.", comment: "Empty state hint when search returns no results" })}
        />
      ) : filteredSchemes.length === 0 ? (
        <EmptySchemesState
          title={t({ message: "No schemes match the selected filters", comment: "Empty state heading when active filters hide all results" })}
          description={
            hasActiveFilters
              ? t({ message: "Clear one or more filters to see the schemes from this chat.", comment: "Empty state hint when filters are active" })
              : t({ message: "Try adjusting the filter options to broaden the list.", comment: "Empty state hint when filters hide all results" })
          }
        />
      ) : (
        <ScrollShadow
          ref={scrollRef}
          className="thin-scrollbar flex-1 overflow-y-scroll p-3"
        >
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {visibleSchemes.map((scheme, index) => {
              return (
                <motion.div
                  key={`${scheme.schemeId}-${cardAnimationVersion}`}
                  initial={
                    reduceMotion ? false : motionPreset.schemeCardEnter.initial
                  }
                  animate={
                    reduceMotion
                      ? undefined
                      : motionPreset.schemeCardEnter.animate
                  }
                  transition={{
                    ...transition.richEntrance,
                    delay: reduceMotion
                      ? 0
                      : Math.min(index, staggerLimit.schemeCards) * stagger,
                  }}
                  className="col-span-1"
                >
                  <SchemeCard
                    scheme={scheme}
                    list={{ id: "chat_results", index }}
                  />
                </motion.div>
              );
            })}
          </div>
          {hasMore && (
            <div ref={sentinelRef} aria-hidden="true" className="h-px" />
          )}
        </ScrollShadow>
      )}
    </div>
  );
}
