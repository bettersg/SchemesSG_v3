"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Trans, useLingui } from "@lingui/react/macro";
import SchemeLogo from "@/components/schemes/scheme-logo";
import { track } from "@/lib/analytics";
import { coverGlow } from "@/lib/design-system/logo-tint";
import { sectionHeading } from "@/lib/design-system/product-styles";
import type { SimilarScheme } from "@/lib/scheme-page.server";
import { cn } from "@/lib/utils";

const arrowStyle =
  "absolute -top-2 z-10 hidden size-11 items-center justify-center rounded-full text-(--schemes-blue-900) transition-colors hover:bg-(--schemes-blue-50) focus-visible:outline-2 focus-visible:outline-(--schemes-blue-600) aria-disabled:cursor-default aria-disabled:text-(--schemes-muted-light) aria-disabled:hover:bg-transparent sm:flex xl:top-[8.25rem]";

/**
 * A shelf of close matches, none of them padding. Every cover is the same size, because a
 * bigger one reads as a recommendation. It scrolls natively, so phones swipe
 * and it works without JavaScript; the arrows page through it.
 */
export default function SimilarSchemes({ schemes }: { schemes: SimilarScheme[] }) {
  const { t } = useLingui();
  const shelfRef = useRef<HTMLUListElement>(null);
  // Null until measured, so arrows never show when they cannot work.
  const [edges, setEdges] = useState<{ start: boolean; end: boolean } | null>(
    null,
  );

  useEffect(() => {
    const shelf = shelfRef.current;
    if (!shelf) return;
    const measure = () => {
      const start = shelf.scrollLeft < 8;
      const end = shelf.scrollLeft + shelf.clientWidth > shelf.scrollWidth - 8;
      // This runs on every scroll step, and a new object would redraw every logo.
      setEdges((edges) =>
        edges?.start === start && edges.end === end ? edges : { start, end },
      );
    };
    measure();
    shelf.addEventListener("scroll", measure, { passive: true });
    window.addEventListener("resize", measure);
    return () => {
      shelf.removeEventListener("scroll", measure);
      window.removeEventListener("resize", measure);
    };
  }, [schemes]);

  const page = (direction: 1 | -1) => {
    const shelf = shelfRef.current;
    if (!shelf) return;
    const reduceMotion = window.matchMedia(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    shelf.scrollBy({
      left: direction * shelf.clientWidth * 0.8,
      behavior: reduceMotion ? "instant" : "smooth",
    });
  };

  return (
    <section
      id="similar"
      aria-labelledby="similar-heading"
      className="relative scroll-mt-20 lg:scroll-mt-6"
    >
      <h2 id="similar-heading" className={cn(sectionHeading, "sm:pr-28 xl:pr-0")}>
        <Trans comment="Section heading: other schemes like this one">
          Similar schemes
        </Trans>
      </h2>
      {edges && !(edges.start && edges.end) && (
        <>
          <button
            type="button"
            aria-label={t({
              message: "Show previous schemes",
              comment: "Aria label: arrow that moves the row of similar schemes back",
            })}
            // Not `disabled`, which drops keyboard focus when the row reaches its end.
            aria-disabled={edges.start}
            onClick={() => page(-1)}
            className={cn(arrowStyle, "right-12 xl:right-auto xl:-left-15")}
          >
            <ChevronLeft size={30} strokeWidth={1.75} aria-hidden="true" />
          </button>
          <button
            type="button"
            aria-label={t({
              message: "Show more schemes",
              comment: "Aria label: arrow that moves the row of similar schemes forward",
            })}
            aria-disabled={edges.end}
            onClick={() => page(1)}
            className={cn(arrowStyle, "right-0 xl:-right-15")}
          >
            <ChevronRight size={30} strokeWidth={1.75} aria-hidden="true" />
          </button>
        </>
      )}
      <ul
        ref={shelfRef}
        className="no-scrollbar -mx-5 mt-5 flex snap-x scroll-px-5 gap-5 overflow-x-auto px-5 pb-2 pt-1 sm:-mx-1 sm:scroll-px-1 sm:gap-8 sm:px-1"
      >
        {schemes.map(({ schemeId, schemeName, agency, image, summary, look }, index) => (
          <li
            key={schemeId}
            className="w-38 shrink-0 snap-start sm:w-44.5"
          >
            <Link
              href={`/schemes/${schemeId}`}
              onClick={() =>
                track("select_item", {
                  item_list_id: "similar_schemes",
                  items: [{ item_id: schemeId, item_name: schemeName, index }],
                })
              }
              className="group block rounded-xl no-underline hover:no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--schemes-blue-600)"
            >
              {/* The same half round behind every cover makes logos from 250
                  different websites look like one set. */}
              <span
                aria-hidden="true"
                className="relative flex h-36 items-end justify-center pb-3 sm:h-40"
              >
                <span
                  className="absolute inset-x-0 bottom-0 h-[58%] rounded-[4.75rem_4.75rem_0.5rem_0.5rem] bg-(--tint-band) sm:rounded-[5.5rem_5.5rem_0.5rem_0.5rem]"
                  style={{ background: coverGlow(look.hues) }}
                />
                <SchemeLogo
                  agency={agency || schemeName}
                  image={image}
                  size="cover"
                  onDark={look.onDark}
                  className="relative transition-transform duration-200 ease-out group-hover:-translate-y-1 motion-reduce:transform-none motion-reduce:transition-none"
                />
              </span>
              <span lang="en" className="mt-4 block">
                <span className="line-clamp-3 text-base font-semibold leading-snug text-(--schemes-blue-900) group-hover:underline">
                  {schemeName}
                </span>
                {agency && (
                  <span className="mt-1 line-clamp-2 text-sm leading-snug text-(--schemes-ink)">
                    {agency}
                  </span>
                )}
                {summary && (
                  <span className="mt-1.5 line-clamp-2 text-sm leading-relaxed text-(--schemes-muted)">
                    {summary}
                  </span>
                )}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
