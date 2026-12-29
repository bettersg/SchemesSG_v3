import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { makeScheme } from "@/test/fixtures/scheme";

const reads = vi.hoisted(() => ({
  getCatalogSnapshot: vi.fn(),
  getCatalogData: vi.fn(),
  getClosestSchemeIds: vi.fn(),
}));
vi.mock("@/lib/schemes.server", () => reads);
const cached = vi.hoisted(() => vi.fn());
vi.mock("next/cache", () => ({
  unstable_cache: (read: () => unknown, key: string[]) => (...args: []) => {
    cached(key[0]);
    return read(...args);
  },
}));

const carers = { schemeType: ["Caregiver Support"], benefits: ["Respite care"], targetAudience: ["Caregivers"] };
const scheme = makeScheme({ schemeId: "a", schemeName: "A", agency: "Agency A", link: "https://a.example", ...carers });
const other = makeScheme({ schemeId: "b", schemeName: "B", agency: "Agency B", link: "https://b.example", description: "Long text", ...carers });
const HOUR = 3_600_000;

/** A fresh module each time: the catalogue is kept for the life of the server. */
const load = async () => (await import("./scheme-page.server")).getSchemePageData;

beforeEach(() => {
  vi.resetModules();
  vi.useFakeTimers();
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  reads.getCatalogSnapshot.mockReset().mockResolvedValue([scheme, other]);
  cached.mockReset();
  reads.getClosestSchemeIds.mockReset().mockImplementation(async (id: string) => (id === "a" ? ["b"] : ["a"]));
  reads.getCatalogData.mockReset().mockResolvedValue({ schemes: [], total: 131, nextCursor: "" });
});
afterEach(() => vi.useRealTimers());

describe("getSchemePageData", () => {
  it("gives a page its similar schemes and tag counts, reading the catalogue once for many pages", async () => {
    const getSchemePageData = await load();

    const page = await getSchemePageData(scheme);
    await getSchemePageData(other);

    expect(page.similar.map((s) => s.schemeId)).toEqual(["b"]);
    expect(page.tags.map(({ value, count }) => [value, count])).toEqual([["Seniors & Caregiving", 131], ["Caregivers", 2]]);
    expect(reads.getCatalogSnapshot).toHaveBeenCalledTimes(1);
  });

  it("still builds the page when the catalogue cannot be read, and tries again next time", async () => {
    const getSchemePageData = await load();
    reads.getCatalogSnapshot.mockRejectedValueOnce(new Error("down"));
    reads.getCatalogData.mockRejectedValueOnce(new Error("down"));

    expect(await getSchemePageData(scheme)).toMatchObject({
      similar: [],
      tags: [{ value: "Seniors & Caregiving", count: undefined }],
    });
    // Stored for a day otherwise, though the next read may work.
    expect(cached).toHaveBeenCalledWith("similar-schemes-retry");
    expect((await getSchemePageData(scheme)).similar).toHaveLength(1);
  });

  it("builds without similar schemes when search cannot rank them, and refreshes the page soon", async () => {
    const getSchemePageData = await load();
    reads.getClosestSchemeIds.mockRejectedValueOnce(new Error("not deployed yet"));

    const page = await getSchemePageData(scheme);

    expect(page.similar).toEqual([]);
    expect(page.tags).toHaveLength(2);
    expect(cached).toHaveBeenCalledWith("similar-schemes-retry");
    cached.mockReset();
    expect((await getSchemePageData(scheme)).similar).toHaveLength(1);
    expect(cached).not.toHaveBeenCalledWith("similar-schemes-retry");
  });

  it("keeps the last good catalogue when a later read fails", async () => {
    const getSchemePageData = await load();
    await getSchemePageData(scheme);
    vi.advanceTimersByTime(HOUR + 1);
    reads.getCatalogSnapshot.mockRejectedValueOnce(new Error("down"));

    expect((await getSchemePageData(scheme)).similar).toHaveLength(1);
  });
});
