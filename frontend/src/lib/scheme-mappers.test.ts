import { describe, expect, it } from "vitest";
import type { RawScheme, RawSchemeData } from "@/types/types";
import { mapCatalogScheme, mapToFullScheme } from "./scheme-mappers";

const date = (last_scraped_update: unknown) => [
  mapCatalogScheme({ last_scraped_update } as RawSchemeData).lastUpdated,
  mapToFullScheme({ last_scraped_update } as RawScheme).lastUpdated,
];

describe("the date a record last changed", () => {
  it("reads both forms the API sends", () => {
    expect(date({ _seconds: 1758460100, _nanoseconds: 994000000 })).toEqual(["2025-09-21T13:08:20.000Z", "2025-09-21T13:08:20.000Z"]);
    expect(date("2026-12-28T10:47:39.352000+00:00")).toEqual(["2026-12-28T10:47:39.352Z", "2026-12-28T10:47:39.352Z"]);
  });

  it("is empty when missing or unreadable, so one bad record cannot stop the build", () => {
    for (const value of [undefined, null, "", "soon", {}]) {
      expect(date(value)).toEqual(["", ""]);
    }
  });
});

describe("contacts", () => {
  const contacts = (raw: object) => mapToFullScheme({ scheme_id: "clinic", ...raw } as RawScheme).contact;

  it("lists a phone number or email once, however often the record repeats it", () => {
    const repeated = { phone: ["6801 7494", "6801 7494"], email: "help@clinic.sg, help@clinic.sg" };

    expect(contacts(repeated)).toEqual([{ phones: ["6801 7494"], emails: ["help@clinic.sg"], address: undefined }]);
    expect(contacts({ ...repeated, planning_area: "Bedok" })).toEqual([
      { planningArea: "Bedok", phones: ["6801 7494"], emails: ["help@clinic.sg"], address: undefined },
    ]);
  });

  // The same shapes as read_centres in backend/functions/new_scheme/centres.py, which writes and reads these fields.
  const [bedok, outram] = ["1 Bedok Road, Singapore 460001", "254 Outram Road, Singapore 169051"];
  const both = { address: [bedok, outram], phone: ["6111 1111", ""], email: ["", "b@example.org"] };
  const card = (planningArea?: string, address?: string, phone?: string, email?: string) => ({
    planningArea,
    address,
    phones: phone ? [phone] : undefined,
    emails: email ? [email] : undefined,
  });

  it.each([
    ["lists in the same order", { ...both, planning_area: ["BEDOK", "OUTRAM"] }, [
      card("BEDOK", bedok, "6111 1111"),
      card("OUTRAM", outram, undefined, "b@example.org"),
    ]],
    ["several addresses but one area, which could be for any of them", { ...both, planning_area: "BEDOK" }, [
      card(undefined, bedok, "6111 1111"),
      card(undefined, outram, undefined, "b@example.org"),
      card("BEDOK"),
    ]],
    ["several addresses and no area", both, [
      card(undefined, bedok, "6111 1111"),
      card(undefined, outram, undefined, "b@example.org"),
    ]],
    ["one phone for every centre", { address: [bedok, outram], phone: "6111 1111", planning_area: ["BEDOK", "OUTRAM"] }, [
      card("BEDOK", bedok, "6111 1111"),
      card("OUTRAM", outram, "6111 1111"),
    ]],
    ["only areas and phones", { phone: ["6111 1111", "6222 2222"], planning_area: ["BEDOK", "OUTRAM"] }, [
      card("BEDOK", undefined, "6111 1111"),
      card("OUTRAM", undefined, "6222 2222"),
    ]],
    ["only areas", { address: null, planning_area: ["BEDOK", "OUTRAM"] }, [card("BEDOK"), card("OUTRAM")]],
    ["one centre in plain text", { address: bedok, phone: "6111 1111", planning_area: "BEDOK" }, [
      card("BEDOK", bedok, "6111 1111"),
    ]],
    ["one centre and an empty list of areas", { address: bedok, phone: "6111 1111", planning_area: [] }, [
      { address: bedok, phones: ["6111 1111"], emails: undefined },
    ]],
    ["more phones than centres, which the last one gets", { ...both, phone: ["6111 1111", "6222 2222", "6333 3333"], planning_area: ["BEDOK", "OUTRAM"] }, [
      card("BEDOK", bedok, "6111 1111"),
      { ...card("OUTRAM", outram, undefined, "b@example.org"), phones: ["6222 2222", "6333 3333"] },
    ]],
    ["one centre in lists", { address: [bedok], phone: ["6111 1111"], planning_area: ["BEDOK"] }, [
      card("BEDOK", bedok, "6111 1111"),
    ]],
  ])("shows every centre: %s", (_shape, raw, expected) => {
    expect(contacts(raw)).toEqual(expected);
  });
});
