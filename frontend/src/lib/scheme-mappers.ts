import type {
  BranchContact,
  RawScheme,
  RawSchemeData,
  Scheme,
  ScrapedDate,
} from "@/types/types";

/** Empty for a date we cannot read: one bad record must not stop the build. */
function toIsoDate(value?: ScrapedDate): string {
  const date = new Date(
    typeof value === "string" ? value : (value?._seconds ?? NaN) * 1_000,
  );
  return Number.isNaN(date.getTime()) ? "" : date.toISOString();
}

export const mapCatalogScheme = (rawData: RawSchemeData): Scheme => ({
  schemeType: rawData.scheme_type || [],
  schemeName: rawData.scheme || "",
  targetAudience: rawData.who_is_it_for || [],
  agency: rawData.agency || "",
  description: rawData.llm_description || rawData.description || "",
  scrapedText: "",
  benefits: rawData.what_it_gives || [],
  link: rawData.link || "",
  image: rawData.image || "",
  searchBooster: "",
  schemeId: rawData.scheme_id || "",
  query: "",
  planningArea: rawData.planning_area || "",
  summary: rawData.summary || "",
  contact: [],
  howToApply: "",
  eligibilityText: "",
  lastUpdated: toIsoDate(rawData.last_scraped_update),
  serviceArea: "",
  status: rawData.status,
  mergedInto: rawData.merged_into,
});

export const mapToScheme = (rawData: RawSchemeData): Scheme => ({
  schemeType: rawData["scheme_type"] || rawData["Scheme Type"] || [],
  schemeName: rawData["scheme"] || rawData["Scheme"] || "",
  targetAudience: rawData["who_is_it_for"] || rawData["Who's it for"] || [],
  agency: rawData["agency"] || rawData["Agency"] || "",
  description:
    rawData.llm_description || rawData.description || rawData.Description || "",
  scrapedText: rawData["scraped_text"] || "",
  benefits: rawData["what_it_gives"] || rawData["What it gives"] || [],
  link: rawData["link"] || rawData["Link"] || "",
  image: rawData["image"] || rawData["Image"] || "",
  searchBooster:
    rawData["search_booster"] || rawData["search_booster(WL)"] || "",
  schemeId: rawData["scheme_id"] || "",
  query: rawData["query"] || "",
  planningArea: rawData["planning_area"] || "",
  summary: rawData["summary"] || "",
  contact: [],
  howToApply:
    (rawData as Record<string, string | undefined>)["how_to_apply"] ||
    (rawData as Record<string, string | undefined>)["How to apply"] ||
    "",
  eligibilityText:
    (rawData as Record<string, string | undefined>)["eligibility_text"] ||
    (rawData as Record<string, string | undefined>)["Eligibility"] ||
    "",
  lastUpdated:
    (rawData as Record<string, string | undefined>)["last_updated"] ||
    (rawData as Record<string, string | undefined>)["Last updated"] ||
    "",
  serviceArea:
    (rawData as Record<string, string | undefined>)["service_area"] ||
    (rawData as Record<string, string | undefined>)["Service area"] ||
    "",
});

/** One list from a comma-separated string or an array. Records repeat values, so each is kept once. */
const splitCsv = (value?: string | string[] | null): string[] | undefined => {
  const parts = [value ?? []]
    .flat()
    .join(",")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
  return parts.length ? [...new Set(parts)] : undefined;
};

// "No Location" is a dataset placeholder, not a planning-area label.
const cleanPlanningArea = (value?: string): string | undefined =>
  value && value !== "No Location" ? value : undefined;

// Scraped sources sometimes return obfuscation text instead of an email address.
const isRealEmail = (value: string): boolean =>
  /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim());

const cleanEmails = (emails?: string[]): string[] | undefined => {
  const valid = emails?.filter(isRealEmail);
  return valid && valid.length ? valid : undefined;
};

/** Areas with no contact details. Keeps real area labels, but no empty placeholder cards. */
const areasOnly = (planningAreas: string[]): BranchContact[] =>
  Array.from(new Set(planningAreas))
    .map(cleanPlanningArea)
    .filter((planningArea): planningArea is string => Boolean(planningArea))
    .map((planningArea) => ({
      planningArea,
      phones: undefined,
      emails: undefined,
      address: undefined,
    }));

const buildContacts = (raw: RawScheme): BranchContact[] => {
  let planningAreas = Array.isArray(raw.planning_area)
    ? raw.planning_area
    : raw.planning_area
      ? [raw.planning_area]
      : undefined;

  // Older records can have several addresses but fewer areas. Show every address, and the areas apart from them: nobody
  // can tell which address an area is for.
  let otherAreas: BranchContact[] = [];
  if (
    Array.isArray(raw.address) &&
    raw.address.length > 1 &&
    planningAreas?.length !== raw.address.length
  ) {
    otherAreas = areasOnly(planningAreas ?? []);
    planningAreas = raw.address.map(() => "");
  }

  if (planningAreas?.length) {
    const fieldCount = (value?: string | string[] | null) =>
      Array.isArray(value) ? value.length : value ? 1 : 0;
    const maxContacts = Math.max(
      fieldCount(raw.phone),
      fieldCount(raw.email),
      fieldCount(raw.address),
    );

    if (maxContacts === 0) {
      return areasOnly(planningAreas);
    }

    if (planningAreas.length === 1) {
      return [
        {
          planningArea: cleanPlanningArea(planningAreas[0]),
          phones: splitCsv(raw.phone),
          emails: cleanEmails(splitCsv(raw.email)),
          address: Array.isArray(raw.address)
            ? raw.address[0]
            : (raw.address ?? undefined),
        },
      ];
    }

    const last = planningAreas.length - 1;
    // One value is for every centre. Values left over at the end go to the last one, so none is hidden.
    const at = (value: string | string[] | null | undefined, index: number) => {
      if (!Array.isArray(value)) return value;
      return index === last ? value.slice(index) : value[index];
    };
    const centres = planningAreas.map((planningArea, index) => {
      const phone = at(raw.phone, index);
      const email = at(raw.email, index);
      const address = Array.isArray(raw.address)
        ? raw.address[index]
        : raw.address;

      return {
        planningArea: cleanPlanningArea(planningArea),
        phones: splitCsv(phone),
        emails: cleanEmails(splitCsv(email)),
        address: address || undefined,
      };
    });
    return [...centres, ...otherAreas];
  }

  const phones = splitCsv(raw.phone);
  const emails = cleanEmails(splitCsv(raw.email));
  const address = Array.isArray(raw.address) ? raw.address[0] : raw.address;

  return phones || emails || address
    ? [{ phones, emails, address: address || undefined }]
    : [];
};

export const mapToFullScheme = (raw: RawScheme): Scheme => ({
  schemeId: raw.scheme_id || "",
  schemeName: raw.scheme || "",
  schemeType: raw.scheme_type || [],
  targetAudience: raw.who_is_it_for || [],
  agency: raw.agency || "",
  description: raw.llm_description || raw.description || "",
  scrapedText: raw.scraped_text || "",
  benefits: raw.what_it_gives || [],
  link: raw.link || "",
  image: raw.image || "",
  searchBooster: raw.search_booster || "",
  query: "",
  planningArea: raw.planning_area || "",
  summary: raw.summary || "",
  contact: buildContacts(raw),
  howToApply: raw.how_to_apply || "",
  eligibilityText: raw.eligibility || "",
  serviceArea:
    (raw.service_area !== "No Service Boundaries" && raw.service_area) || "",
  status: raw.status,
  mergedInto: raw.merged_into,
  lastUpdated: toIsoDate(raw.last_scraped_update),
});
