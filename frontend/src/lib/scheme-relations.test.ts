import { describe, expect, it } from "vitest";
import { makeScheme } from "@/test/fixtures/scheme";
import type { Scheme } from "@/types/types";
import { getSchemeTags, pickSimilarSchemes } from "./scheme-relations";

/** Names follow the 28 Dec 2026 catalogue, cut down to the tags that decide a match. */
const scheme = (
  schemeId: string,
  agency: string,
  needs: string[],
  interventions: string[],
  audience: string[],
  overrides: Partial<Scheme> = {},
) =>
  makeScheme({
    schemeId,
    schemeName: schemeId,
    agency,
    schemeType: needs,
    benefits: interventions,
    targetAudience: audience,
    link: `https://${schemeId}.test`,
    ...overrides,
  });

const respite = scheme("respite-care", "Loving Heart", ["Caregiver Support"], ["Respite care"], ["Caregivers"]);
const carers = scheme("carer-support", "Apex Day Centre", ["Caregiver Support"], ["Respite care", "Counselling"], ["Caregivers"]);
const collaborating = scheme("collaborating-with-caregivers", "TOUCH Community Services", ["Caregiver Support"], ["Respite care", "Counselling"], ["Caregivers"]);
const legalAid = scheme("legal-aid", "Legal Aid Bureau", ["Legal Aid"], ["Legal aid and services"], ["Low income"]);
const grief = scheme("grief-group", "NCCS", ["Mental Health"], ["Support groups"], ["Individuals struggling with loss"]);
const rentGrant = scheme("rent-grant", "Housing Agency", ["Financial Assistance"], ["Financial assistance for housing"], ["Low income"]);
const bursary = scheme("bursary", "Education Agency", ["Financial Assistance"], ["Financial assistance for education"], ["Students"]);
const mortgage = scheme("mortgage-help", "Home Fund", ["Financial Assistance"], ["Financial assistance for housing"], ["Low income"]);
const catalogue = [respite, carers, collaborating, legalAid, grief, rentGrant, bursary, mortgage];

/** Search ranks every scheme, so the picks come from its order and our rules. */
const similarIds = (source: Scheme, all: Scheme[] = catalogue, ranked = all.map((s) => s.schemeId)) =>
  pickSimilarSchemes(source, all, ranked).map((s) => s.schemeId);

describe("pickSimilarSchemes", () => {
  it("lists schemes for the same Need in the order search ranks them", () => {
    expect(similarIds(collaborating, catalogue, ["legal-aid", "carer-support", "respite-care"])).toEqual(["carer-support", "respite-care"]);
    expect(similarIds(collaborating, catalogue, ["respite-care", "legal-aid", "carer-support"])).toEqual(["respite-care", "carer-support"]);
  });

  it("skips a scheme search still knows but the catalogue no longer lists", () => {
    expect(similarIds(collaborating, catalogue, ["deleted", "respite-care"])).toEqual(["respite-care"]);
  });

  it("returns nothing when no scheme shares the Need, rather than padding", () => {
    expect(similarIds(legalAid)).toEqual([]);
  });

  it("needs a shared specific Intervention when the only shared Need is broad", () => {
    // A rent grant and a bursary are both "Financial Assistance" but solve different problems.
    expect(similarIds(rentGrant)).toEqual(["mortgage-help"]);
  });

  it("never lists the scheme itself, an unpublished scheme, or a second listing of one already shown", () => {
    const inactive = { ...carers, schemeId: "inactive", agency: "Closed A", link: "https://closed-a.test", status: "inactive" as const };
    const retired = { ...carers, schemeId: "retired", agency: "Closed B", link: "https://closed-b.test", status: "retired" as const };
    const sameLink = { ...carers, schemeId: "same-link", agency: "Reseller" };
    const copyOfSource = { ...collaborating, schemeId: "copy-of-source", agency: "Reseller B" };

    expect(similarIds(collaborating, [...catalogue, inactive, retired, sameLink, copyOfSource])).toEqual([
      "respite-care",
      "carer-support",
    ]);
  });

  it("shows one scheme per agency and none from the scheme's own, whatever spelling is stored", () => {
    const own = { ...respite, schemeId: "own", agency: "Touch Community Services (TCS)", link: "https://own.test" };
    const second = { ...respite, schemeId: "second", agency: "Loving Heart (LH)", link: "https://second.test" };

    expect(similarIds(collaborating, [...catalogue, own, second])).toEqual(["respite-care", "carer-support"]);
  });

  it("treats two names on one website as one agency, but not two pages on a shared site", () => {
    const at = (schemeId: string, agency: string, link: string) => ({ ...respite, schemeId, agency, link });

    expect(
      similarIds(collaborating, [
        collaborating,
        at("own-under-another-name", "TOUCH Youth", `${collaborating.link}/youth`),
        at("shine", "SHINE", "https://www.shine.test/a"),
        at("shine-again", "SHINE Children & Youth Services", "https://shine.test/b"),
        at("page-one", "Agency One", "https://www.facebook.com/one"),
        at("page-two", "Agency Two", "https://www.facebook.com/two"),
      ]),
    ).toEqual(["shine", "page-one", "page-two"]);
  });

  it("stops at twelve", () => {
    const many = Array.from({ length: 20 }, (_, i) => ({ ...carers, schemeId: `c${i}`, agency: `Agency ${i}`, link: `https://c${i}.test` }));

    expect(similarIds(collaborating, [...many, legalAid, grief])).toHaveLength(12);
  });
});

describe("getSchemeTags", () => {
  const sibling = { ...grief, schemeId: "sibling", agency: "Touch Community Services (TCS)" };

  it("offers the category, then up to three audiences, then the agency, each with the size of the list it opens", () => {
    expect(getSchemeTags(collaborating, [...catalogue, sibling], { "Seniors & Caregiving": 131 })).toEqual([
      { kind: "category", value: "Seniors & Caregiving", href: "/catalog/seniors-caregiving", count: 131 },
      { kind: "audience", value: "Caregivers", href: "/catalog?audience=Caregivers", count: 3 },
      { kind: "agency", value: "TOUCH Community Services", href: "/catalog?agency=TOUCH+Community+Services", count: 2 },
    ]);
  });

  it("leaves out an audience or agency whose list would hold only this scheme", () => {
    expect(getSchemeTags(legalAid, [legalAid, grief], {})).toEqual([
      { kind: "category", value: "Legal & Safety", href: "/catalog/legal-safety", count: undefined },
    ]);
  });

  it("names each category once and keeps to three audiences", () => {
    const broad = scheme("broad", "Solo", ["Healthcare", "Mental Health"], [], ["Seniors", "Families", "Youth", "Adults"]);
    const twin = { ...broad, schemeId: "twin", agency: "Other" };

    expect(getSchemeTags(broad, [broad, twin], {}).map((tag) => tag.value)).toEqual(["Health & Wellbeing", "Seniors", "Families", "Youth"]);
  });
});
