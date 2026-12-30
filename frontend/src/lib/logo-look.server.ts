import "server-only";

import { unstable_cache } from "next/cache";
import { PHASE_PRODUCTION_BUILD } from "next/constants";

/**
 * `turbopackIgnore` makes Node load the installed package. Turbopack would load
 * it through a link in `.next/node_modules`, which Firebase does not upload, and
 * then no page can be built after a deploy (vercel/next.js#87737).
 *
 * Firebase installs sharp 0.33 whatever package.json says, because the site uses
 * `next/image`. Only use what 0.33 has.
 */
async function loadSharp() {
  const { default: sharp } = await import(
    /* turbopackIgnore: true */ "sharp"
  ).catch((error) => {
    // The page still loads without its logo's colours, so nothing else would show it.
    console.error("Logo colours are off: sharp failed to load", error);
    throw error;
  });
  // Scheme pages refresh inside a 512 MiB function. libvips would otherwise keep
  // decoded images and start a thread per core.
  sharp.cache(false);
  sharp.concurrency(1);
  return sharp;
}

/** What a scheme page takes from an agency's logo. */
export type LogoLook = {
  /** OKLCH hues of its separate colours, most used first. Empty for black, grey, missing or unreadable logos. */
  hues: number[];
  /** The logo is white on transparent, so it has to be drawn dark to be seen. */
  onDark: boolean;
};

const NO_LOOK: LogoLook = { hues: [], onDark: false };
const SAMPLE_PX = 64;
const MAX_BYTES = 2_000_000;
const MAX_PIXELS = 16_000_000;
const TIMEOUT_MS = 4_000;
const MAX_REDIRECTS = 3;
const IS_BUILD = process.env.NEXT_PHASE === PHASE_PRODUCTION_BUILD;
/**
 * A build reads a logo again after a month. A server never does: its files are
 * dated 1980 when deployed, so any shorter time counts every answer the build
 * made as expired, and each new server would read every logo live.
 */
const REVALIDATE_SECONDS = IS_BUILD ? 2_592_000 : 3_200_000_000;
/** Hue is counted in 10 degree steps, then averaged over the winner and its neighbours. */
const BINS = 36;
const MAX_HUES = 4;
/** Hues closer than this, in steps, are shades of one colour. */
const SAME_COLOUR = 4;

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

/**
 * Redirects are followed one by one, so each address passes the same check.
 * shortcut: a public name that resolves to a private address still passes. The
 * caller only ever sees colours; resolve names first if that changes.
 */
async function fetchLogo(url: string, signal: AbortSignal, redirects = MAX_REDIRECTS): Promise<Response | null> {
  if (!isFetchable(url)) return null;
  const response = await fetch(url, {
    cache: "no-store",
    headers: { accept: "image/*" },
    redirect: "manual",
    signal,
  });
  const next = response.headers.get("location");
  if (response.status < 300 || response.status > 399 || !next) return response;
  await response.body?.cancel();
  return redirects > 0 ? fetchLogo(new URL(next, url).href, signal, redirects - 1) : null;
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
    return { hues: [], onDark };
  }

  const around = (bin: number) =>
    [-1, 0, 1].map((step) => (bin + step + BINS) % BINS);
  const total = (bin: number) =>
    around(bin).reduce((sum, near) => sum + bins[near], 0);
  const hues: number[] = [];
  while (hues.length < MAX_HUES) {
    const peak = bins.reduce(
      (best, _, bin) => (total(bin) > total(best) ? bin : best),
      0,
    );
    // After the first, a colour has to be more than a speck or a soft edge.
    if (hues.length > 0 && total(peak) < Math.max(12, coloured * 0.07)) break;
    // Averaged as angles, because 359 and 1 are neighbours.
    let x = 0;
    let y = 0;
    for (const bin of around(peak)) {
      const angle = ((bin + 0.5) * 2 * Math.PI) / BINS;
      x += bins[bin] * Math.cos(angle);
      y += bins[bin] * Math.sin(angle);
    }
    hues.push(Math.round(((Math.atan2(y, x) * 180) / Math.PI + 360) % 360));
    for (let step = -SAME_COLOUR; step <= SAME_COLOUR; step += 1) {
      bins[(peak + step + BINS) % BINS] = 0;
    }
  }
  return { hues, onDark: false };
}

/** Null as soon as the body passes the limit: a size header can be absent or wrong. */
async function readBody(response: Response): Promise<Buffer | null> {
  if (Number(response.headers.get("content-length")) > MAX_BYTES) return null;
  const reader = response.body?.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const chunk = await reader?.read();
    if (!chunk?.value) return Buffer.concat(chunks);
    size += chunk.value.byteLength;
    if (size > MAX_BYTES) {
      await reader?.cancel();
      return null;
    }
    chunks.push(chunk.value);
  }
}

async function toPixels(
  sharp: Awaited<ReturnType<typeof loadSharp>>,
  image: Buffer,
): Promise<Buffer> {
  return sharp(image, { limitInputPixels: MAX_PIXELS })
    .resize(SAMPLE_PX, SAMPLE_PX, { fit: "inside" })
    .toColourspace("srgb")
    .ensureAlpha()
    .raw()
    .toBuffer();
}

/**
 * One logo at a time per server, download included. A page needs up to
 * thirteen, and several pages refreshing together ran the 512 MiB function out
 * of memory when their images waited side by side. Builds have the memory, and
 * each page only has a minute.
 */
const queues: Promise<unknown>[] = Array.from(
  { length: IS_BUILD ? 6 : 1 },
  () => Promise.resolve(),
);
let turn = 0;
function inTurn<T>(read: () => Promise<T>): Promise<T> {
  turn = (turn + 1) % queues.length;
  const next = queues[turn].then(read);
  queues[turn] = next.catch(() => undefined);
  return next;
}

/**
 * Worked out at build time and deployed with the server, because Next's data
 * cache ships with it. A page that refreshes finds its answers there, and only
 * a new logo is read live. The images are never cached: hundreds of them would
 * sit in memory.
 */
const readLogo = unstable_cache(
  (url: string): Promise<LogoLook> =>
    inTurn(async () => {
      const response = await fetchLogo(url, AbortSignal.timeout(TIMEOUT_MS));
      // Thrown answers are not cached, so a busy website is asked again by the
      // next server. A missing or broken logo is an answer.
      if (response && (response.status === 429 || response.status >= 500)) {
        throw new Error(`Logo fetch failed: ${response.status}`);
      }
      const image = response?.ok ? await readBody(response) : null;
      if (!image) return NO_LOOK;
      // Outside the catch: failing to load is not an answer about this logo.
      const sharp = await loadSharp();
      const pixels = await toPixels(sharp, image).catch(() => null);
      return pixels ? readPixels(pixels) : NO_LOOK;
    }),
  // Named for what is stored, so an answer kept by an older version is not reused.
  ["logo-hues"],
  { revalidate: REVALIDATE_SECONDS },
);

// A logo appears on its own pages and in many similar-scheme lists. Failures
// stay too, or one dead website would hold up every page that shows it.
const looks = new Map<string, Promise<LogoLook>>();

/** Never throws: a page without its logo's colour is still a complete page. */
export function getLogoLook(url: string): Promise<LogoLook> {
  if (!isFetchable(url)) return Promise.resolve(NO_LOOK);
  let look = looks.get(url);
  if (!look) {
    look = readLogo(url).catch(() => NO_LOOK);
    looks.set(url, look);
  }
  return look;
}
