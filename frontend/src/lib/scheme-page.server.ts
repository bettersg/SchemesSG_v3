import "server-only";

import {
  type SchemeCategory,
  resolveSchemeCategories,
} from "@/lib/design-system/categories";
import { type LogoLook, getLogoLook } from "@/lib/logo-look.server";
import {
  type SchemeTag,
  getSchemeTags,
  pickSimilarSchemes,
} from "@/lib/scheme-relations";
import { getAllCatalogSchemes, getCatalogData } from "@/lib/schemes.server";
import type { Scheme } from "@/types/types";

export type SimilarScheme = Pick<
  Scheme,
  "schemeId" | "schemeName" | "agency" | "image" | "summary"
> & { look: LogoLook };

export type SchemePageData = {
  look: LogoLook;
  similar: SimilarScheme[];
  tags: SchemeTag[];
};

/**
 * Everything a scheme page shows beyond the scheme itself. It reads the public
 * catalogue the build already enumerates, so the links are in the HTML. A failed
 * read costs the page its similar schemes or a count, never the page.
 */
export async function getSchemePageData(scheme: Scheme): Promise<SchemePageData> {
  const categories = resolveSchemeCategories(scheme.schemeType);
  const [look, catalogue, totals] = await Promise.all([
    getLogoLook(scheme.image),
    getAllCatalogSchemes().catch((error: unknown) => {
      console.error("Similar schemes skipped: catalogue read failed", error);
      return [];
    }),
    Promise.all(
      categories.map(async (category) => {
        const page = await getCatalogData(category).catch(() => null);
        return [category, page?.total] as const;
      }),
    ),
  ]);
  const similar = await Promise.all(
    pickSimilarSchemes(scheme, catalogue).map(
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
      catalogue,
      Object.fromEntries(totals) as Partial<Record<SchemeCategory, number>>,
    ),
  };
}
