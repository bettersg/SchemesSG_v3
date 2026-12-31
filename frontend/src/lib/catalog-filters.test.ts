import { describe, expect, it } from "vitest";
import {
  formatPlanningArea,
  getCatalogFilterHref,
  getSelectedCategories,
  parseCatalogQuery,
  toggleValue,
} from "./catalog-filters";

describe("catalog filters", () => {
  it("keeps the first category on its static route and puts the rest in the query", () => {
    expect(getCatalogFilterHref({})).toBe("/catalog");
    expect(getCatalogFilterHref({ categories: ["Financial Assistance"] })).toBe(
      "/catalog/financial-assistance",
    );
    expect(
      getCatalogFilterHref({
        categories: ["Financial Assistance", "Education"],
        areas: ["BEDOK", "TOA PAYOH"],
      }),
    ).toBe(
      "/catalog/financial-assistance?category=Education&area=BEDOK&area=TOA+PAYOH",
    );
    expect(getCatalogFilterHref({ areas: ["BEDOK"] })).toBe("/catalog?area=BEDOK");
  });

  it("links to an audience or an agency", () => {
    expect(
      getCatalogFilterHref({
        audiences: ["Persons with disabilities (PWDs)"],
        agencies: ["Tan & Sons"],
      }),
    ).toBe(
      "/catalog?audience=Persons+with+disabilities+%28PWDs%29&agency=Tan+%26+Sons",
    );
  });

  it("reads audiences and agencies as given, once each", () => {
    const params = new URLSearchParams(
      "audience=Caregivers&audience=%20Caregivers%20&audience=&agency=TOUCH",
    );

    expect(parseCatalogQuery(params, "All")).toEqual({
      categories: [],
      areas: [],
      audiences: ["Caregivers"],
      agencies: ["TOUCH"],
    });
  });

  it("reads repeated query values, ignoring unknown categories and the route's own", () => {
    const params = new URLSearchParams(
      "category=education&category=Bogus&category=Financial%20Assistance&area=bedok&area=BEDOK",
    );

    expect(parseCatalogQuery(params, "Financial Assistance")).toEqual({
      categories: ["Education"],
      areas: ["BEDOK"],
      audiences: [],
      agencies: [],
    });
  });

  it("puts the route category first and treats All as no category", () => {
    expect(getSelectedCategories("Education", ["Housing & Food"])).toEqual([
      "Education",
      "Housing & Food",
    ]);
    expect(getSelectedCategories("All", ["Housing & Food"])).toEqual([
      "Housing & Food",
    ]);
  });

  it("toggles a value in or out of a selection", () => {
    expect(toggleValue(["A"], "B")).toEqual(["A", "B"]);
    expect(toggleValue(["A", "B"], "A")).toEqual(["B"]);
  });

  it("formats planning areas for display", () => {
    expect(formatPlanningArea("TOA PAYOH")).toBe("Toa Payoh");
    expect(formatPlanningArea("NORTH-EASTERN ISLANDS")).toBe(
      "North-Eastern Islands",
    );
  });
});
