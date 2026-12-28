import "server-only";

import sharp from "sharp";

/** What a scheme page takes from an agency's logo. */
export type LogoLook = {
  /** OKLCH hue of the colour most of the logo uses. Null for black, grey, missing or unreadable logos. */
  hue: number | null;
  /** The logo is white on transparent, so it needs a dark tile to be seen. */
  onDark: boolean;
};

const NO_LOOK: LogoLook = { hue: null, onDark: false };
const SAMPLE_PX = 64;
const MAX_BYTES = 5_000_000;
const TIMEOUT_MS = 5_000;
const WEEK_SECONDS = 604_800;
/** Hue is counted in 10 degree steps, then averaged over the winner and its neighbours. */
const BINS = 36;

/**
 * Logo addresses come from reviewed scheme records but point at about 250 other
 * websites, and this runs on our server. Only public https names are fetched.
 */
function isFetchable(url: string) {
  try {
    const { protocol, hostname } = new URL(url);
    return (
      protocol === "https:" &&
      /\.[a-z]{2,}$/i.test(hostname) &&
      !/\.(internal|local|localhost)$/i.test(hostname)
    );
  } catch {
    return false;
  }
}

/** sRGB bytes to OKLCH lightness, chroma and hue in degrees (Björn Ottosson's matrices). */
function toOklch(red: number, green: number, blue: number) {
  const [r, g, b] = [red, green, blue].map((byte) => {
    const c = byte / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  const lightness = 0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s;
  const a = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s;
  const bb = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s;
  return {
    lightness,
    chroma: Math.hypot(a, bb),
    hue: ((Math.atan2(bb, a) * 180) / Math.PI + 360) % 360,
  };
}

function readPixels(rgba: Buffer): LogoLook {
  const bins = new Array<number>(BINS).fill(0);
  let visible = 0;
  let nearWhite = 0;
  let coloured = 0;
  for (let i = 0; i < rgba.length; i += 4) {
    if (rgba[i + 3] < 128) continue;
    visible += 1;
    const { lightness, chroma, hue } = toOklch(rgba[i], rgba[i + 1], rgba[i + 2]);
    if (lightness > 0.93 && chroma < 0.04) {
      nearWhite += 1;
    } else if (chroma >= 0.045) {
      bins[Math.floor(hue / (360 / BINS))] += 1;
      coloured += 1;
    }
  }

  const transparent = rgba.length / 4 - visible;
  const onDark = transparent > visible * 0.05 && nearWhite > visible * 0.9;
  const ink = visible - nearWhite;
  // A speck of colour in a black logo is not the logo's colour.
  if (onDark || coloured < 12 || coloured < ink * 0.06) {
    return { hue: null, onDark };
  }

  const around = (bin: number) =>
    [-1, 0, 1].map((step) => (bin + step + BINS) % BINS);
  const total = (bin: number) =>
    around(bin).reduce((sum, near) => sum + bins[near], 0);
  const peak = bins.reduce(
    (best, _, bin) => (total(bin) > total(best) ? bin : best),
    0,
  );
  // Averaged as angles, because 359 and 1 are neighbours.
  let x = 0;
  let y = 0;
  for (const bin of around(peak)) {
    const angle = ((bin + 0.5) * 2 * Math.PI) / BINS;
    x += bins[bin] * Math.cos(angle);
    y += bins[bin] * Math.sin(angle);
  }
  return {
    hue: Math.round(((Math.atan2(y, x) * 180) / Math.PI + 360) % 360),
    onDark: false,
  };
}

async function readLogo(url: string): Promise<LogoLook> {
  const response = await fetch(url, {
    headers: { accept: "image/*" },
    signal: AbortSignal.timeout(TIMEOUT_MS),
    next: { revalidate: WEEK_SECONDS },
  });
  if (!response.ok) throw new Error(`Logo fetch failed: ${response.status}`);
  if (Number(response.headers.get("content-length")) > MAX_BYTES) {
    throw new Error("Logo is too large");
  }
  const { data } = await sharp(await response.arrayBuffer(), {
    limitInputPixels: 50_000_000,
  })
    .resize(SAMPLE_PX, SAMPLE_PX, { fit: "inside" })
    .toColourspace("srgb")
    .ensureAlpha()
    .raw()
    .toBuffer({ resolveWithObject: true });
  return readPixels(data);
}

// One logo appears on its own pages and in many similar-scheme lists, so each
// server works it out once. Failures are dropped so the next page tries again.
const looks = new Map<string, Promise<LogoLook>>();

/** Never throws: a page without its logo's colour is still a complete page. */
export async function getLogoLook(url: string): Promise<LogoLook> {
  if (!isFetchable(url)) return NO_LOOK;
  let look = looks.get(url);
  if (!look) {
    look = readLogo(url);
    looks.set(url, look);
  }
  try {
    return await look;
  } catch {
    looks.delete(url);
    return NO_LOOK;
  }
}
