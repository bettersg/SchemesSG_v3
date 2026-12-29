import "server-only";

import { unstable_cache } from "next/cache";
import {
  type SchemeCategory,
  resolveSchemeCategories,
} from "@/lib/design-system/categories";
import { type LogoLook, getLogoLook } from "@/lib/logo-look.server";
import {
  type SchemeSummary,
  type SchemeTag,
  getSchemeTags,
  pickSimilarSchemes,
} from "@/lib/scheme-relations";
import {
  getCatalogData,
  getCatalogSnapshot,
  getClosestSchemeIds,
} from "@/lib/schemes.server";
import type { Scheme } from "@/types/types";

export type SimilarScheme = Pick<
  SchemeSummary,
  "schemeId" | "schemeName" | "agency" | "image" | "summary"
> & { look: LogoLook };

export type SchemePageData = {
  look: LogoLook;
  similar: SimilarScheme[];
  tags: SchemeTag[];
};

const CATALOGUE_TTL_MS = 3_600_000;
const RETRY_MS = 60_000;
let catalogue: { expires: number; schemes: Promise<SchemeSummary[]> } | null =
  null;

/**
 * The catalogue, once per server instead of once per page, and without the
 * descriptions that are most of its size. Pages refresh inside a 512 MiB
 * function, several at a time. A failed read keeps the last good copy.
 */
function readCatalogue(): Promise<SchemeSummary[]> {
  if (catalogue && Date.now() < catalogue.expires) return catalogue.schemes;
  const previous = catalogue?.schemes;
  const schemes = getCatalogSnapshot()
    .then((all) =>
      all.map(
        ({ schemeId, schemeName, agency, image, summary, link, status, schemeType, targetAudience }) => ({
          schemeId, schemeName, agency, image, summary, link, status, schemeType, targetAudience,
        }),
      ),
    )
    .catch((error: unknown) => {
      console.error("Catalogue read failed on a scheme page", error);
      catalogue = previous
        ? { expires: Date.now() + RETRY_MS, schemes: previous }
        : null;
      return previous ?? [];
    });
  catalogue = { expires: Date.now() + CATALOGUE_TTL_MS, schemes };
  return schemes;
}

/**
 * Reading a cached value makes a page refresh as often as that value does. The
 * site can deploy minutes before the API it reads, and without this those pages
 * would go a day without similar schemes.
 */
const refreshPageSoon = unstable_cache(async () => true, ["similar-schemes-retry"], {
  revalidate: 300,
});

async function readClosestIds(schemeId: string): Promise<string[]> {
  try {
    return await getClosestSchemeIds(schemeId);
  } catch (error) {
    console.error(`Similar schemes read failed for ${schemeId}`, error);
    await refreshPageSoon();
    return [];
  }
}

/**
 * Everything a scheme page shows beyond the scheme itself. It reads the public
 * catalogue the build already enumerates, so the links are in the HTML. A failed
 * read costs the page its similar schemes and some tags until it soon refreshes,
 * never the page.
 */
export async function getSchemePageData(scheme: Scheme): Promise<SchemePageData> {
  const categories = resolveSchemeCategories(scheme.schemeType);
  const [look, schemes, closestIds, totals] = await Promise.all([
    getLogoLook(scheme.image),
    readCatalogue(),
    readClosestIds(scheme.schemeId),
    Promise.all(
      categories.map(async (category) => {
        const page = await getCatalogData(category).catch(() => null);
        return [category, page?.total] as const;
      }),
    ),
  ]);
  if (schemes.length === 0) await refreshPageSoon();
  const similar = await Promise.all(
    pickSimilarSchemes(scheme, schemes, closestIds).map(
      async ({ schemeId, schemeName, agency, image, summary }) => ({
        schemeId,
        schemeName,
        agency,
        image,
        summary,
        look: await getLogoLook(image),
      }),
    ),
  );
  return {
    look,
    similar,
    tags: getSchemeTags(
      scheme,
      schemes,
      Object.fromEntries(totals) as Partial<Record<SchemeCategory, number>>,
    ),
  };
}
