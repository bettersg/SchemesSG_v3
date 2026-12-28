import {
  type SchemeCategory,
  resolveSchemeCategories,
} from "@/lib/design-system/categories";
import { getCatalogFilterHref } from "@/lib/catalog-filters";
import type { Scheme } from "@/types/types";

/** Needs too wide to make two schemes similar on their own: a rent grant and a bursary share one. */
const BROAD_NEEDS = new Set([
  "Financial Assistance",
  "Low Income",
  "General Public Support",
  "Community Funding",
  "Referral and Information Services",
]);
const MAX_SIMILAR = 12;
const MAX_AUDIENCE_TAGS = 3;
/** Tuned by reading results for the 28 Dec 2026 catalogue: below this, matches share a tag but not a problem. */
const MIN_SIMILARITY = 0.38;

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
  | "benefits"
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

type Weights = Map<string, number>;

/** Need counts most, then what you get, then who it is for. */
const tagsOf = (scheme: SchemeSummary): Weights =>
  new Map([
    ...scheme.schemeType.map((tag) => [`need:${tag}`, 3] as const),
    ...scheme.benefits.map((tag) => [`intervention:${tag}`, 2] as const),
    ...scheme.targetAudience.map((tag) => [`audience:${tag}`, 1.5] as const),
  ]);

// Every scheme page of one build compares against the same catalogue array.
const vectorsByCatalogue = new WeakMap<
  SchemeSummary[],
  (scheme: SchemeSummary) => Weights
>();

/** Tags weighted by kind and rarity, scaled so a scheme with many tags gains nothing from having them. */
function getVectorizer(catalogue: SchemeSummary[]) {
  const known = vectorsByCatalogue.get(catalogue);
  if (known) return known;
  const uses = new Map<string, number>();
  for (const scheme of catalogue) {
    for (const tag of tagsOf(scheme).keys()) {
      uses.set(tag, (uses.get(tag) ?? 0) + 1);
    }
  }
  const cache = new WeakMap<SchemeSummary, Weights>();
  const vectorize = (scheme: SchemeSummary): Weights => {
    let vector = cache.get(scheme);
    if (!vector) {
      const weighted = [...tagsOf(scheme)].map(
        ([tag, weight]) =>
          [tag, weight * Math.log((catalogue.length + 1) / (uses.get(tag) ?? 1))] as const,
      );
      const length = Math.hypot(...weighted.map(([, weight]) => weight)) || 1;
      vector = new Map(weighted.map(([tag, weight]) => [tag, weight / length]));
      cache.set(scheme, vector);
    }
    return vector;
  };
  vectorsByCatalogue.set(catalogue, vectorize);
  return vectorize;
}

function sharesNeed(a: SchemeSummary, b: SchemeSummary) {
  const needs = b.schemeType.filter((need) => a.schemeType.includes(need));
  if (needs.some((need) => !BROAD_NEEDS.has(need))) return true;
  return (
    needs.length > 0 &&
    b.benefits.some(
      (benefit) => a.benefits.includes(benefit) && !benefit.includes("(general)"),
    )
  );
}

/**
 * Schemes that address the same Need, closest first. One per agency and none
 * from the scheme's own, so no logo repeats. Short or empty rather than padded.
 */
export function pickSimilarSchemes(
  scheme: SchemeSummary,
  catalogue: SchemeSummary[],
): SchemeSummary[] {
  const vectorize = getVectorizer(catalogue);
  const target = vectorize(scheme);
  const seenAgencies = new Set([agencyKey(scheme.agency)]);
  const listing = (s: SchemeSummary) => `${s.schemeName}|${s.agency}`.toLowerCase();
  const seenListings = new Set([scheme.link, listing(scheme)]);

  return catalogue
    .filter(
      (other) =>
        other.schemeId !== scheme.schemeId &&
        isListed(other) &&
        sharesNeed(scheme, other),
    )
    .map((other) => {
      let similarity = 0;
      for (const [tag, weight] of vectorize(other)) {
        similarity += weight * (target.get(tag) ?? 0);
      }
      return { other, similarity };
    })
    .filter(({ similarity }) => similarity >= MIN_SIMILARITY)
    .sort((a, b) => b.similarity - a.similarity)
    .map(({ other }) => other)
    .filter((other) => {
      const agency = agencyKey(other.agency);
      if (
        seenAgencies.has(agency) ||
        (other.link && seenListings.has(other.link)) ||
        seenListings.has(listing(other))
      ) {
        return false;
      }
      seenAgencies.add(agency);
      seenListings.add(other.link).add(listing(other));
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
