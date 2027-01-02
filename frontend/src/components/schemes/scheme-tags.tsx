"use client";

import Link from "next/link";
import { ArrowDown } from "lucide-react";
import { plural } from "@lingui/core/macro";
import { Trans, useLingui } from "@lingui/react/macro";
import { CATEGORY_LABELS } from "@/lib/design-system/category-labels";
import { termLabel } from "@/lib/design-system/term-labels";
import type { SchemeTag } from "@/lib/scheme-relations";
import { cn } from "@/lib/utils";

const tagStyle =
  "inline-flex min-h-11 max-w-full items-center gap-2 rounded-md px-3 py-1.5 text-sm font-semibold leading-snug no-underline transition-colors hover:no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--schemes-blue-600) lg:pointer-fine:min-h-9";

/**
 * Newsreader Italic's "&" and "/" (Production Type, SIL OFL 1.1) as outlines, so
 * no font is downloaded for them. Sizes are the font's own, in ems.
 */
const SYMBOLS = {
  "&": {
    viewBox: "100 -1360 1305 1379",
    style: { height: "0.794em", width: "0.751em", verticalAlign: "-0.011em" },
    outline: "M939 221 901 181Q829 108 754.5 64.5Q680 21 605.5 1.0Q531 -19 458 -19Q340 -19 260.0 22.5Q180 64 140.0 137.0Q100 210 100 305Q100 374 121.0 438.0Q142 502 193.5 561.0Q245 620 334.5 672.5Q424 725 560 771L619 797Q732 845 802.5 900.5Q873 956 905.5 1019.0Q938 1082 938 1151Q938 1210 901.0 1248.0Q864 1286 793 1286Q708 1286 654.0 1252.0Q600 1218 574.0 1163.5Q548 1109 548 1047Q548 993 564.0 937.0Q580 881 610 831L1056 96L1227 37L1219 0H954L513 738Q483 789 463.0 838.0Q443 887 433.5 933.0Q424 979 424 1021Q424 1122 473.5 1198.5Q523 1275 608.0 1317.5Q693 1360 799 1360Q886 1360 944.0 1332.0Q1002 1304 1031.0 1254.5Q1060 1205 1060 1141Q1060 1058 1018.0 989.5Q976 921 884.5 859.0Q793 797 642 732L586 715Q443 663 367.0 598.0Q291 533 263.0 462.0Q235 391 235 320Q235 220 303.0 156.0Q371 92 503 92Q589 92 680.5 122.0Q772 152 860 238L895 275Q938 324 978.0 389.0Q1018 454 1055.0 538.0Q1092 622 1124 728L985 776L997 813H1405L1394 776L1229 728Q1164 559 1090.5 433.5Q1017 308 939 221Z",
  },
  "/": {
    viewBox: "-49 -1340 1049 1340",
    style: { height: "0.772em", width: "0.604em", verticalAlign: "0" },
    outline: "M-49 0 882 1340H1000L68 0Z",
  },
};

function DrawnSymbol({ symbol }: { symbol: keyof typeof SYMBOLS }) {
  const { viewBox, style, outline } = SYMBOLS[symbol];
  return (
    <svg viewBox={viewBox} aria-hidden="true" className="inline overflow-visible" style={style}>
      <path transform="scale(1,-1)" fill="currentColor" d={outline} />
    </svg>
  );
}

/**
 * Draws "&" and "/", and the words "and" and "or" when asked. The word stays in
 * the text for screen readers. Agency names keep their words, which are part of
 * the name.
 */
function TagText({ text, drawWords }: { text: string; drawWords?: boolean }) {
  return text
    .split(drawWords ? /(&|\/|\band\b|\bor\b)/ : /(&|\/)/)
    .map((part, index) =>
      index % 2 === 0 ? (
        part
      ) : (
        <span key={index}>
          <span className="sr-only">{part}</span>
          <DrawnSymbol symbol={part === "/" || part === "or" ? "/" : "&"} />
        </span>
      ),
    );
}

/**
 * An audience in the visitor's language, or an agency's name, which stays
 * English. The size sits here too, so English text does not get the larger
 * Chinese and Tamil minimum.
 */
function TagName({ tag }: { tag: SchemeTag }) {
  const { i18n } = useLingui();
  const isAudience = tag.kind === "audience";
  const { text, lang } = isAudience
    ? termLabel(i18n, tag.value)
    : { text: tag.value, lang: "en" };
  return (
    <span lang={lang} className="text-sm leading-snug">
      <TagText text={text} drawWords={isAudience} />
    </span>
  );
}

/** Ways on from a scheme: down to similar ones, or into the catalogue. */
export default function SchemeTags({
  tags,
  hasSimilar,
  hasSteps,
  className,
}: {
  tags: SchemeTag[];
  hasSimilar: boolean;
  /** Phones and tablets get a way past the details to "How to apply". Desktops show it without much scrolling. */
  hasSteps: boolean;
  className?: string;
}) {
  const { t, i18n } = useLingui();
  if (tags.length === 0 && !hasSimilar && !hasSteps) return null;
  const withinPage = cn(
    tagStyle,
    "bg-(--tint-band) text-(--tint-text) hover:bg-(--tint-strong)",
  );

  return (
    <ul
      aria-label={t({
        message: "Find more schemes",
        comment: "Aria label for the list of tags on a scheme page. Each tag opens a list of schemes",
      })}
      // relative: the visually hidden counts must not escape the swipe row.
      className={cn("no-scrollbar relative flex gap-2 max-md:pb-1", className)}
    >
      {hasSteps && (
        <li className="shrink-0 lg:hidden">
          <a href="#how-to-apply" className={withinPage}>
            <Trans comment="Section heading: instructions for applying">How to apply</Trans>
            <ArrowDown size={15} aria-hidden="true" />
          </a>
        </li>
      )}
      {hasSimilar && (
        <li className="shrink-0">
          <a href="#similar" className={withinPage}>
            <Trans comment="Tag on a scheme page: jumps down to the similar schemes on the same page">
              Similar
            </Trans>
            <ArrowDown size={15} aria-hidden="true" />
          </a>
        </li>
      )}
      {tags.map((tag) => (
        <li key={tag.href} className="max-md:shrink-0 md:min-w-0">
          <Link
            href={tag.href}
            className={cn(
              tagStyle,
              "bg-(--schemes-tag-bg) text-(--schemes-ink) hover:bg-(--schemes-blue-50)",
            )}
          >
            {tag.kind === "category" ? (
              <span>
                <TagText text={i18n._(CATEGORY_LABELS[tag.value])} />
              </span>
            ) : (
              <TagName tag={tag} />
            )}
            {tag.count !== undefined && (
              <span className="font-normal text-(--schemes-muted)">
                <span aria-hidden="true">{tag.count}</span>
                <span className="sr-only">
                  {t({
                    message: `, ${plural(tag.count, { one: "# scheme", other: "# schemes" })}`,
                    comment: "Read out after a tag's name by screen readers, e.g. 'Caregivers, 113 schemes'",
                  })}
                </span>
              </span>
            )}
          </Link>
        </li>
      ))}
    </ul>
  );
}
