import {
  type SchemeCategory,
  resolveSchemeCategories,
} from "@/lib/design-system/categories";
import { getCatalogFilterHref } from "@/lib/catalog-filters";
import { siteOf } from "@/lib/utils";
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

/** Pages on these belong to whoever made them, so a shared address says nothing. */
const SHARED_SITES = new Set(["facebook.com", "instagram.com", "linkedin.com", "sites.google.com", "docs.google.com", "forms.gle", "linktr.ee"]);

/**
 * One agency often has several names: "SHINE" and "SHINE Children & Youth
 * Services". Its website is the same, so either one matching is enough.
 */
const agencyMarks = ({ agency, link }: SchemeSummary) => {
  const site = siteOf(link);
  return [agencyKey(agency), SHARED_SITES.has(site) ? "" : site].filter(Boolean);
};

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
 * Schemes that address the same Need, in the order search ranks them. One per
 * agency and none from the scheme's own, so no logo repeats. Short or empty
 * rather than padded.
 */
export function pickSimilarSchemes(
  scheme: SchemeSummary,
  catalogue: SchemeSummary[],
  closestIds: string[],
): SchemeSummary[] {
  const byId = new Map(catalogue.map((other) => [other.schemeId, other]));
  const seenAgencies = new Set(agencyMarks(scheme));
  const listing = (s: SchemeSummary) => `${s.schemeName}|${s.agency}`.toLowerCase();
  const seenListings = new Set([scheme.link, listing(scheme)]);

  return closestIds
    .flatMap((id) => byId.get(id) ?? [])
    .filter((other) => {
      const marks = agencyMarks(other);
      if (
        other.schemeId === scheme.schemeId ||
        !isListed(other) ||
        !sharesNeed(scheme, other) ||
        marks.some((mark) => seenAgencies.has(mark)) ||
        (other.link && seenListings.has(other.link)) ||
        seenListings.has(listing(other))
      ) {
        return false;
      }
      marks.forEach((mark) => seenAgencies.add(mark));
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
