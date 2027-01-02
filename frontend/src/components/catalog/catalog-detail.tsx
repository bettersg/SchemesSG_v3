"use client";
import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useSearchParams } from "next/navigation";
import { getCatalogSchemes } from "@/lib/schemes";
import type { CatalogPageData, Scheme } from "@/types/types";
import { Skeleton, Spinner } from "@heroui/react";
import Link from "next/link";
import SchemeCard from "@/components/schemes/scheme-card";
import { type CatalogCategory } from "@/lib/design-system/categories";
import CatalogCategorySelect from "@/components/catalog/catalog-category-select";
import { ph } from "@lingui/core/macro";
import { useLingui } from "@lingui/react/macro";
import {
  type CatalogFilterState,
  catalogFilterKey,
  getCatalogFilterHref,
  getSelectedCategories,
  parseCatalogQuery,
} from "@/lib/catalog-filters";
import { planningAreaLabel } from "@/lib/planning-area-labels";
import { termLabel } from "@/lib/design-system/term-labels";
import { CATEGORY_LABELS } from "@/lib/design-system/category-labels";
import {
  productCard,
  productPageShell,
} from "@/lib/design-system/product-styles";
import EmptyState from "@/components/feedback/empty-state";
import { StatusTextShimmer } from "@/components/chat/status-text-shimmer";
import { Search, X } from "lucide-react";
import { Footer } from "@/components/layout/footer";

type CatalogLoadState =
  "loadingInitial" | "ready" | "loadingMore" | "exhausted";

type CatalogPageClientProps = {
  initialCategory: CatalogCategory;
  initialData?: CatalogPageData;
};

const NO_EXTRA_FILTERS: CatalogFilterState = {
  categories: [],
  areas: [],
  audiences: [],
  agencies: [],
};

// Reads the filters in the query string on the client. Its own Suspense boundary keeps
// the statically rendered page (and its first page of schemes) out of the
// client-only bailout that useSearchParams triggers on a prerendered route.
function CatalogQueryReader({
  routeCategory,
  onChange,
}: {
  routeCategory: CatalogCategory;
  onChange: (filters: CatalogFilterState) => void;
}) {
  const searchParams = useSearchParams();
  // null outside the App Router (e.g. component tests): no query, no extra filters.
  const query = searchParams?.toString() ?? "";
  useEffect(() => {
    onChange(parseCatalogQuery(new URLSearchParams(query), routeCategory));
  }, [query, routeCategory, onChange]);
  return null;
}

function CatalogGridSkeleton() {
  const { t } = useLingui();
  return (
    <div
      aria-label={t`Loading schemes`}
      className="mx-auto grid grid-cols-1 gap-4 sm:grid-cols-2 lg:max-w-[68rem] lg:grid-cols-3 2xl:max-w-none 2xl:grid-cols-4"
    >
      {Array.from({ length: 8 }).map((_, index) => (
        <div
          key={index}
          className={`${productCard} flex min-h-[172px] flex-col gap-3 p-4`}
        >
          {/* Mirrors SchemeCard: 64px logo against three rows (name, agency,
              one chip), then the summary. */}
          <div className="flex items-start gap-3">
            <Skeleton className="h-16 w-16 shrink-0 rounded-lg" />
            <div className="flex min-w-0 flex-1 flex-col gap-1.5">
              <Skeleton className="h-3.5 w-4/5 rounded-full" />
              <Skeleton className="h-3 w-1/2 rounded-full" />
              <Skeleton className="h-5 w-24 rounded-full" />
            </div>
          </div>
          <div className="flex flex-col gap-2">
            <Skeleton className="h-3 w-full rounded-full" />
            <Skeleton className="h-3 w-5/6 rounded-full" />
          </div>
        </div>
      ))}
    </div>
  );
}

export default function CatalogPageClient({
  initialCategory,
  initialData,
}: CatalogPageClientProps) {
  const { t, i18n } = useLingui();
  const activeCategory = initialCategory;
  const [extraFilters, setExtraFilters] =
    useState<CatalogFilterState>(NO_EXTRA_FILTERS);
  const selectedCategories = useMemo(
    () => getSelectedCategories(activeCategory, extraFilters.categories),
    [activeCategory, extraFilters.categories],
  );
  const { areas: selectedAreas, audiences, agencies } = extraFilters;
  // Lower-cased as the catalog has always been requested; the API ignores case.
  const requestCategories = useMemo(
    () => selectedCategories.map((category) => category.toLowerCase()),
    [selectedCategories],
  );
  // The route's server read covers only the route's own category; anything in
  // the query string needs a client read.
  const hasExtraFilters =
    catalogFilterKey(extraFilters) !== catalogFilterKey(NO_EXTRA_FILTERS);
  const selection = { ...extraFilters, categories: selectedCategories };
  const filterKey = catalogFilterKey(selection);
  const handleQueryChange = useCallback((next: CatalogFilterState) => {
    setExtraFilters((prev) =>
      catalogFilterKey(prev) === catalogFilterKey(next) ? prev : next,
    );
  }, []);
  // The route hands over its server read, so hydration can render the first
  // page without fetching it again.
  const hasInitialData = initialData !== undefined;
  const initialLoadState: CatalogLoadState = !hasInitialData
    ? "loadingInitial"
    : initialData?.nextCursor
      ? "ready"
      : "exhausted";
  const [schemes, setSchemes] = useState<Scheme[]>(
    hasInitialData ? (initialData?.schemes ?? []) : [],
  );
  const [totalCount, setTotalCount] = useState<number | null>(
    hasInitialData ? (initialData?.total ?? null) : null,
  );
  const [loadState, setLoadState] =
    useState<CatalogLoadState>(initialLoadState);

  // states for search feature (tbc)
  // const [searchQuery, setSearchQuery] = useState("");
  // const [inputValue, setInputValue] = useState("");

  const scrollRef = useRef<HTMLDivElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const cursorRef = useRef(
    hasInitialData ? (initialData?.nextCursor ?? "") : "",
  );
  const requestIdRef = useRef(0);
  const hasUserScrolledRef = useRef(false);
  const isLoadingInitial = loadState === "loadingInitial";
  const isLoadingMore = loadState === "loadingMore";

  const loadMoreSchemes = useCallback(() => {
    const cursor = cursorRef.current;
    if (loadState !== "ready" || !cursor || !hasUserScrolledRef.current) {
      return;
    }

    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    hasUserScrolledRef.current = false;
    setLoadState("loadingMore");

    getCatalogSchemes(
      { categories: requestCategories, areas: selectedAreas, audiences, agencies },
      cursor,
    )
      .then((r) => {
        if (requestIdRef.current !== requestId) return;
        setSchemes((prev) => [...prev, ...r.schemes]);
        cursorRef.current = r.nextCursor;
        setLoadState(r.nextCursor ? "ready" : "exhausted");
      })
      .catch(() => {
        if (requestIdRef.current === requestId) {
          setLoadState(cursorRef.current ? "ready" : "exhausted");
        }
      });
  }, [
    requestCategories,
    selectedAreas,
    audiences,
    agencies,
    loadState,
    // searchQuery
  ]);

  useEffect(() => {
    const root = scrollRef.current;
    const target = bottomRef.current;
    if (!root || !target) return;

    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting && hasUserScrolledRef.current) {
          loadMoreSchemes();
        }
      },
      {
        root,
        rootMargin: "0px 0px 240px 0px",
      },
    );

    observer.observe(target);

    return () => {
      observer.disconnect();
    };
  }, [loadMoreSchemes]);

  useEffect(() => {
    const root = scrollRef.current;
    if (!root) return;

    const handleScroll = () => {
      if (root.scrollTop > 0) {
        hasUserScrolledRef.current = true;
      }
      if (root.scrollHeight - root.scrollTop - root.clientHeight < 320) {
        loadMoreSchemes();
      }
    };

    root.addEventListener("scroll", handleScroll, { passive: true });

    return () => {
      root.removeEventListener("scroll", handleScroll);
    };
  }, [loadMoreSchemes]);

  useEffect(() => {
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    hasUserScrolledRef.current = false;
    scrollRef.current?.scrollTo({ top: 0 });

    if (hasInitialData && initialData && !hasExtraFilters) {
      setSchemes(initialData.schemes);
      setTotalCount(initialData.total);
      cursorRef.current = initialData.nextCursor;
      setLoadState(initialData.nextCursor ? "ready" : "exhausted");
      return;
    }

    cursorRef.current = "";
    setLoadState("loadingInitial");
    setTotalCount(null);
    getCatalogSchemes({
      categories: requestCategories,
      areas: selectedAreas,
      audiences,
      agencies,
    }).then((r) => {
      if (requestIdRef.current !== requestId) return;
      setSchemes(r.schemes);
      setTotalCount(r.total);
      cursorRef.current = r.nextCursor;
      setLoadState(r.nextCursor ? "ready" : "exhausted");
    });
    // filterKey stands for every selected filter; those are fresh arrays on
    // every query change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterKey, hasInitialData, initialData]);

  const shownCount = schemes.length;
  // The keys stay English for requests and URLs; the heading shows their labels.
  const categoriesLabel =
    [
      ...selectedCategories.map((category) =>
        i18n._(CATEGORY_LABELS[category]),
      ),
      ...audiences.map((audience) => termLabel(i18n, audience).text),
      ...agencies,
    ].join(", ") || t`All schemes`;
  // Set by links from scheme pages. There is no picker for them, so each shows
  // as a filter the visitor can take off.
  const linkedFilters = [
    ...audiences.map((value) => ({
      value,
      ...termLabel(i18n, value),
      label: t({
        message: "Who it’s for",
        comment: "Row label on a scheme page and filter label in the catalogue: the groups a scheme helps",
      }),
      without: { audiences: audiences.filter((a) => a !== value) },
    })),
    ...agencies.map((value) => ({
      value,
      text: value,
      lang: "en" as const,
      label: t({
        message: "Agency",
        comment: "Filter label in the catalogue: the organisation that runs the schemes",
      }),
      without: { agencies: agencies.filter((a) => a !== value) },
    })),
  ];
  const areasLabel = selectedAreas
    .map((area) => planningAreaLabel(i18n, area))
    .join(", ");
  const heading = selectedAreas.length
    ? t({
        message: `${categoriesLabel} in ${areasLabel}`,
        comment:
          "Catalogue heading: selected categories, audiences and agencies (or All schemes), then the planning areas they are filtered to",
      })
    : categoriesLabel;

  // search feature (tbc)
  return (
    <div
      ref={scrollRef}
      className={`${productPageShell} relative flex flex-col`}
    >
      {/* Header with Search Bar */}
      {/* <div className="bg-gradient-to-br from-[#042C53] to-[#185FA5] px-4 sm:px-8 lg:px-16 pt-10 pb-8">
        <div className="max-w-[960px] mx-auto">
          <p className="text-[10px] font-bold uppercase tracking-widest text-white/50 mb-2">
            Scheme Catalog
          </p>
          <h1 className="mb-2 font-(family-name:--font-head) text-2xl font-bold text-white sm:text-3xl">
            Explore all schemes
          </h1>
          <p className="text-sm text-white/65 mb-5">
            Browse 500+ social assistance schemes from 200+ agencies across
            Singapore.
          </p>
          <form
            onSubmit={handleSearch}
            className="flex gap-2 bg-white/12 border border-white/20 rounded-xl px-4 py-2.5 max-w-[520px] backdrop-blur-sm"
          >
            <Search
              size={16}
              strokeWidth={1.5}
              className="mt-0.5 shrink-0 text-white/60"
            />
            <input
              value={inputValue}
              onChange={(e) => setInputValue(e.target.value)}
              placeholder="Search scheme name or keyword…"
              className="flex-1 bg-transparent text-white placeholder:text-white/50 text-sm outline-none"
            />
            <button
              type="submit"
              className="px-3 py-1 rounded-lg bg-[#EF9F27] text-white text-xs font-semibold"
            >
              Search
            </button>
          </form>
          <div className="flex gap-5 mt-4 text-xs text-white/60">
            <span>
              <strong className="text-white">{total || "500+"} </strong>schemes
            </span>
            <span className="border-l border-white/15 pl-5">
              <strong className="text-white">200+</strong> agencies
            </span>
            <span className="border-l border-white/15 pl-5">
              Updated <strong className="text-white">weekly</strong>
            </span>
          </div>
        </div>
      </div> */}

      <div className="flex">
        {/* max-w-7xl with the navbar's px-6, so the grid's outer edge lines up
            with the nav and footer on wide screens. Wider than the shared
            productPageContent (max-w-5xl) on purpose: that cap protects the
            65-75ch reading measure on prose pages, and a card grid has no prose
            to protect. Prose routes stay at 5xl. */}
        <div className="mx-auto min-w-0 max-w-7xl flex-1 px-4 sm:px-6">
          <div className="sticky top-0 z-20 bg-(--schemes-bg) pb-4 pt-2 sm:pb-3">
            {/* The count reads first on desktop and the controls sit opposite
                it; below lg the controls come first, so the count stays
                directly above the grid it describes. Side by side needs lg:
                long picker values leave a 640-1000px heading a few words wide
                and push Search out of view. There the heading wraps first, down
                to its longest word, and only then do the pickers shrink. */}
            <div className="flex flex-col gap-4 lg:grid lg:grid-cols-[minmax(min-content,1fr)_auto] lg:items-center lg:gap-3">
              <h1
                className="order-2 font-(family-name:--font-head) text-xl font-semibold text-(--schemes-blue-900) sm:text-2xl lg:order-none">
                {isLoadingInitial ? (
                  <StatusTextShimmer>
                    {filterKey === catalogFilterKey(NO_EXTRA_FILTERS)
                      ? t`Finding schemes across all categories…`
                      : t({
                          message: `Finding ${heading} schemes…`,
                          comment:
                            "Catalogue loading status; heading is the selected categories and areas",
                        })}
                  </StatusTextShimmer>
                ) : (
                  <>
                    {/* Agency names, and audiences without a translation, are
                        English. The count after them is not. */}
                    <span
                      lang={
                        linkedFilters.length > 0 &&
                        linkedFilters.every(({ lang }) => lang) &&
                        selectedCategories.length + selectedAreas.length === 0
                          ? "en"
                          : undefined
                      }
                    >
                      {heading}
                    </span>
                    <span className="ml-2 align-middle text-sm font-semibold text-(--schemes-blue-600)">
                      {totalCount !== null && schemes.length < totalCount
                        ? t`(${shownCount} of ${totalCount})`
                        : `(${totalCount ?? schemes.length})`}
                    </span>
                  </>
                )}
              </h1>
              {/* Mobile: category takes a full row, area and search share the
                  next, so neither picker is truncated or pushes search off
                  screen. From sm up it is one content-width row whose pickers
                  shrink and truncate before it overflows. */}
              <div className="order-1 grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 sm:flex lg:order-none lg:min-w-0">
                {/* Names the dimension: the h1 already states the active
                    category, so an unlabelled trigger reads as a badge. */}
                <span className="hidden shrink-0 text-xs font-semibold uppercase tracking-wide text-(--schemes-muted) sm:inline">
                  {t({
                    message: "Category",
                    comment: "Label beside the catalogue filter button",
                  })}
                </span>
                {/* Fills the row on mobile, content-width (capped) from sm up.
                    Width rather than flex-basis: HeroUI's button base is w-fit,
                    and a flex-1 basis of 0 fights it. */}
                <Suspense fallback={null}>
                  <CatalogQueryReader
                    routeCategory={activeCategory}
                    onChange={handleQueryChange}
                  />
                </Suspense>
                <CatalogCategorySelect
                  selection={selection}
                  className="col-span-2 w-full min-w-0 sm:w-auto sm:max-w-64"
                />
                {/* The map pin names this dimension, so it needs no label. */}
                <CatalogCategorySelect
                  kind="area"
                  selection={selection}
                  className="w-full min-w-0 sm:w-auto sm:max-w-64"
                />
                <Link
                  href="/"
                  aria-label={t`Search schemes`}
                  className="inline-flex min-h-11 shrink-0 items-center gap-1.5 rounded-full border border-(--schemes-blue-100) bg-(--schemes-blue-50) px-4 py-2 text-sm font-semibold text-(--schemes-blue-600) transition-[background-color,border-color,color] hover:border-(--schemes-blue-600) hover:bg-(--schemes-blue-600) hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-(--schemes-blue-100)"
                >
                  <Search size={18} strokeWidth={2} />
                  {t`Search`}
                </Link>
              </div>
            </div>
            {linkedFilters.length > 0 && (
              <ul className="mt-3 flex flex-wrap gap-2">
                {linkedFilters.map(({ value, text, lang, label, without }) => (
                  <li key={`${label}:${value}`}>
                    <Link
                      href={getCatalogFilterHref({ ...selection, ...without })}
                      aria-label={t({
                        message: `Remove filter: ${ph({ value: text })}`,
                        comment: "Catalogue: link that removes one filter; value is an audience or agency name",
                      })}
                      className="inline-flex min-h-11 items-center gap-2 rounded-3xl border border-(--schemes-blue-100) bg-(--schemes-blue-50) px-4 py-2 text-sm font-semibold text-(--schemes-blue-900) no-underline transition-colors hover:bg-(--schemes-blue-100) hover:no-underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-(--schemes-blue-400)"
                    >
                      <span>
                        <span className="font-normal text-(--schemes-muted)">
                          {label}:
                        </span>{" "}
                        <span lang={lang}>{text}</span>
                      </span>
                      <X size={16} strokeWidth={2} aria-hidden="true" className="shrink-0" />
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </div>
          {isLoadingInitial ? (
            <CatalogGridSkeleton />
          ) : schemes.length === 0 ? (
            <EmptyState
              title={t`No schemes found`}
              description={t`Try a different search or category`}
            />
          ) : (
            <div className="mx-auto grid grid-cols-1 gap-4 sm:grid-cols-2 lg:max-w-[68rem] lg:grid-cols-3 2xl:max-w-none 2xl:grid-cols-4">
              {schemes.map((s, index) => (
                <SchemeCard
                  key={s.schemeId}
                  scheme={s}
                  headingLevel={2}
                  list={{ id: "catalog", index }}
                />
              ))}
            </div>
          )}
          <div ref={bottomRef} className="flex justify-center py-6">
            {isLoadingMore && <Spinner />}
          </div>
        </div>
      </div>
      <Footer />
    </div>
  );
}
