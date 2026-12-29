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
