import sharp from "sharp";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getLogoLook } from "./logo-look.server";

// Outside a Next server there is no store to cache in.
vi.mock("next/cache", () => ({
  unstable_cache: <T extends (...args: never[]) => unknown>(read: T) => read,
}));

let logoNumber = 0;
/** A fresh address each time, because a logo is read once per server. */
const nextUrl = () => `https://agency.test/logo-${(logoNumber += 1)}.png`;

type Rgba = [r: number, g: number, b: number, alpha?: number];

/** A 100x100 PNG on `ground`, with one centred rectangle per ink. Sizes are percentages of the width. */
async function logo(ground: Rgba, ...inks: { colour: Rgba; width: number }[]) {
  const swatch = ([r, g, b, alpha = 1]: Rgba, width: number, height: number) =>
    sharp({
      create: { width, height, channels: 4, background: { r, g, b, alpha } },
    }).png();
  const layers = await Promise.all(
    inks.map(async ({ colour, width }, i) => ({
      input: await swatch(colour, width, 20).toBuffer(),
      top: i * 25,
      left: 0,
    })),
  );
  return swatch(ground, 100, 100).composite(layers).toBuffer();
}

const serve = (body: Buffer | null, init?: ResponseInit) =>
  vi.mocked(fetch).mockResolvedValue(
    new Response(body ? new Uint8Array(body) : null, init),
  );

const WHITE: Rgba = [255, 255, 255];
const CLEAR: Rgba = [0, 0, 0, 0];

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe("getLogoLook", () => {
  it("finds the colour most of the logo uses, ignoring its white ground and black text", async () => {
    serve(
      await logo(
        WHITE,
        { colour: [200, 30, 30], width: 80 },
        { colour: [0, 0, 0], width: 100 },
        { colour: [30, 90, 200], width: 20 },
      ),
    );

    const { hues: [hue], onDark } = await getLogoLook(nextUrl());

    // Red sits near 25 degrees in OKLCH, blue near 260.
    expect(hue).toBeGreaterThan(15);
    expect(hue).toBeLessThan(35);
    expect(onDark).toBe(false);
  });

  it("lists every separate colour, most used first, and not two shades of one", async () => {
    serve(
      await logo(
        WHITE,
        { colour: [30, 90, 200], width: 90 },
        { colour: [120, 200, 20], width: 50 },
        { colour: [70, 120, 215], width: 40 },
        { colour: [220, 40, 40], width: 2 },
      ),
    );

    const { hues } = await getLogoLook(nextUrl());

    // Blue, then lime. Not the lighter blue, nor the speck of red.
    expect(hues).toHaveLength(2);
    expect(Math.abs(hues[0] - 262)).toBeLessThan(15);
    expect(Math.abs(hues[1] - 130)).toBeLessThan(15);
  });

  it("averages across 0 degrees, where pinks meet reds", async () => {
    serve(await logo(WHITE, { colour: [226, 0, 122], width: 90 }));

    const { hues: [hue] } = await getLogoLook(nextUrl());

    expect(hue > 340 || hue < 15).toBe(true);
  });

  it("has no colour for a black and grey logo", async () => {
    serve(
      await logo(
        WHITE,
        { colour: [20, 20, 20], width: 80 },
        { colour: [130, 130, 130], width: 60 },
      ),
    );

    expect(await getLogoLook(nextUrl())).toEqual({ hues: [], onDark: false });
  });

  it("asks for a dark tile when a transparent logo is drawn in white", async () => {
    serve(await logo(CLEAR, { colour: WHITE, width: 70 }));

    expect(await getLogoLook(nextUrl())).toEqual({ hues: [], onDark: true });
  });

  it.each([
    ["is missing", () => serve(null, { status: 404 })],
    ["is on a website that is busy", () => serve(null, { status: 503 })],
    ["is not an image", () => serve(Buffer.from("<html>blocked</html>"))],
    ["cannot be reached", () => vi.mocked(fetch).mockRejectedValue(new TypeError("fetch failed"))],
    [
      "says it is larger than we will read",
      () => serve(Buffer.alloc(10), { headers: { "content-length": "9000000" } }),
    ],
    ["turns out larger than we will read", () => serve(Buffer.alloc(2_000_001))],
  ])("falls back to no colour when the logo %s", async (_, arrange) => {
    arrange();

    expect(await getLogoLook(nextUrl())).toEqual({ hues: [], onDark: false });
  });

  it.each(["", "http://agency.test/logo.png", "https://127.0.0.1/logo.png", "https://localhost/logo.png", "https://metadata.google.internal/logo.png", "file:///etc/passwd", "not a url"])(
    "never requests %j",
    async (url) => {
      expect(await getLogoLook(url)).toEqual({ hues: [], onDark: false });
      expect(fetch).not.toHaveBeenCalled();
    },
  );

  it("reads each logo once, even one that fails, so a dead website cannot slow every page", async () => {
    const [working, dead] = [nextUrl(), nextUrl()];
    serve(await logo(WHITE, { colour: [30, 90, 200], width: 80 }));
    await getLogoLook(working);
    expect((await getLogoLook(working)).hues[0]).toBeGreaterThan(240);

    vi.mocked(fetch).mockRejectedValue(new TypeError("fetch failed"));
    await getLogoLook(dead);
    await getLogoLook(dead);

    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("logs that the image library is missing, and still answers", async () => {
    const image = await logo(WHITE, { colour: [30, 90, 200], width: 80 });
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    vi.resetModules();
    vi.doMock("sharp", () => {
      throw new Error("Cannot find module");
    });
    try {
      const { getLogoLook: getLook } = await import("./logo-look.server");
      serve(image);

      expect(await getLook(nextUrl())).toEqual({ hues: [], onDark: false });
      expect(logged).toHaveBeenCalledWith(expect.stringContaining("sharp"), expect.any(Error));
    } finally {
      vi.doUnmock("sharp");
      logged.mockRestore();
    }
  });

  it("follows a redirect to another public address, and never to a private one", async () => {
    const image = await logo(WHITE, { colour: [200, 30, 30], width: 80 });
    const moved = (location: string) => new Response(null, { status: 302, headers: { location } });
    vi.mocked(fetch)
      .mockResolvedValueOnce(moved("/new.png"))
      .mockResolvedValueOnce(new Response(new Uint8Array(image)));
    expect((await getLogoLook(nextUrl())).hues).toHaveLength(1);

    for (const address of ["http://10.0.0.5:8080/admin", "https://169.254.169.254/", "https://metadata.google.internal/"]) {
      vi.mocked(fetch).mockReset().mockResolvedValue(moved(address));
      expect(await getLogoLook(nextUrl())).toEqual({ hues: [], onDark: false });
      expect(fetch).toHaveBeenCalledOnce();
    }
  });
});
