import {
  type SchemeCategory,
  resolveSchemeCategories,
} from "@/lib/design-system/categories";
import { getCatalogFilterHref } from "@/lib/catalog-filters";
import type { Scheme } from "@/types/types";

const MAX_SIMILAR = 12;
const MAX_AUDIENCE_TAGS = 3;

/** The parts of a scheme that decide a match or appear on a cover. */
export type SchemeSummary = Pick<
  Scheme,
  | "schemeId"
  | "schemeName"
  | "agency"
  | "image"
  | "summary"
  | "link"
  | "status"
  | "schemeType"
  | "targetAudience"
>;

export const isListed = ({ status }: Pick<Scheme, "status">) =>
  status !== "inactive" && status !== "retired";

/**
 * "TOUCH Community Services" and "Touch Community Services (TCS)" are one agency.
 * Same rule as `agency_key` in the catalog API, so counts match the list it returns.
 */
const agencyKey = (name: string) =>
  name
    .toLowerCase()
    .replace(/\([^)]*\)/g, "")
    .replace(/[^a-z0-9]/g, "");

const plain = (text: string) => text.toLowerCase().replaceAll("&", "and").replace(/[^\p{L}\p{N}]/gu, "");
const withoutBrackets = (text: string) => text.replace(/\([^)]*\)/g, "");

/**
 * The catalogue has some schemes twice: one name from one agency, however it is
 * spelled, or one name and link. A shared link alone is not enough, because an
 * agency often describes several schemes on one page.
 */
const listingKeys = ({ schemeName, agency, link }: SchemeSummary) => [
  `${plain(schemeName)}|${plain(withoutBrackets(agency))}`,
  ...(link ? [`${plain(withoutBrackets(schemeName))}|${link}`] : []),
];

/**
 * The schemes the API found similar enough, best match first, its own agency's
 * included. Short or empty, never padded.
 */
export function pickSimilarSchemes(
  scheme: SchemeSummary,
  catalogue: SchemeSummary[],
  closestIds: string[],
): SchemeSummary[] {
  const byId = new Map(catalogue.map((other) => [other.schemeId, other]));
  const seen = new Set(listingKeys(scheme));

  return closestIds
    .flatMap((id) => byId.get(id) ?? [])
    .filter((other) => {
      const keys = listingKeys(other);
      if (other.schemeId === scheme.schemeId || !isListed(other) || keys.some((key) => seen.has(key))) return false;
      keys.forEach((key) => seen.add(key));
      return true;
    })
    .slice(0, MAX_SIMILAR);
}

export type SchemeTag = (
  | { kind: "category"; value: SchemeCategory }
  | { kind: "audience" | "agency"; value: string }
) & {
  href: string;
  /** Size of the list the tag opens. Missing when we could not read it. */
  count?: number;
};

/** Ways into the catalogue from a scheme. Tags that would only lead back to this scheme are left out. */
export function getSchemeTags(
  scheme: SchemeSummary,
  catalogue: SchemeSummary[],
  categoryTotals: Partial<Record<SchemeCategory, number>>,
): SchemeTag[] {
  const listed = catalogue.filter(isListed);
  const agency = agencyKey(scheme.agency);
  const tags: SchemeTag[] = [
    ...resolveSchemeCategories(scheme.schemeType).map((category) => ({
      kind: "category" as const,
      value: category,
      href: getCatalogFilterHref({ categories: [category] }),
      count: categoryTotals[category],
    })),
    ...scheme.targetAudience.slice(0, MAX_AUDIENCE_TAGS).map((audience) => ({
      kind: "audience" as const,
      value: audience,
      href: getCatalogFilterHref({ audiences: [audience] }),
      count: listed.filter((s) => s.targetAudience.includes(audience)).length,
    })),
    {
      kind: "agency",
      value: scheme.agency,
      href: getCatalogFilterHref({ agencies: [scheme.agency] }),
      count: agency
        ? listed.filter((s) => agencyKey(s.agency) === agency).length
        : 0,
    },
  ];
  return tags.filter((tag) => tag.count === undefined || tag.count > 1);
}
