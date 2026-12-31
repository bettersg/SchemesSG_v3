import type { CSSProperties } from "react";

/** Set on an element, then used below it as `bg-(--tint-band)` and so on. */
type LogoTint = CSSProperties &
  Record<"--tint-band" | "--tint-strong" | "--tint-text", string>;

/** 1 at a hue, falling to 0 at `width` degrees away. */
const nearness = (hue: number, to: number, width: number) =>
  Math.max(0, 1 - Math.abs(((hue - to + 540) % 360) - 180) / width);

/**
 * Header colours from an agency's logo. Only the hue is the logo's: lightness
 * and strength are ours, so contrast never depends on the logo. Reds get less
 * strength because they read as an alarm sooner than other hues. Without a hue
 * the page uses the Schemes.sg blue.
 */
export function logoTint([hue]: number[]): LogoTint {
  if (hue === undefined) {
    return {
      "--tint-band": "oklch(0.921 0.032 250)",
      "--tint-strong": "var(--schemes-blue-100)",
      "--tint-text": "var(--schemes-blue-800)",
    };
  }
  const redness = nearness(hue, 25, 35);
  return {
    "--tint-band": toRgb(0.936, 0.041 - 0.013 * redness, hue),
    "--tint-strong": toRgb(0.89, 0.07 - 0.022 * redness, hue),
    "--tint-text": toRgb(0.36, 0.085, hue),
  };
}

/**
 * OKLCH as an sRGB colour every screen can show (Björn Ottosson's matrices). The
 * palest pinks and violets fall just outside, and Chrome draws the edge of a
 * gradient in such a colour as a line of cyan.
 */
function toRgb(lightness: number, chroma: number, hue: number, alpha = 1): string {
  const a = chroma * Math.cos((hue * Math.PI) / 180);
  const b = chroma * Math.sin((hue * Math.PI) / 180);
  const l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (lightness - 0.0894841775 * a - 1.291485548 * b) ** 3;
  const [red, green, blue] = [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ].map((linear) => {
    const inside = Math.min(1, Math.max(0, linear));
    return Math.round(255 * (inside <= 0.0031308 ? 12.92 * inside : 1.055 * inside ** (1 / 2.4) - 0.055));
  });
  return `rgb(${red} ${green} ${blue} / ${alpha})`;
}

/** A pale light in one hue. Yellow needs more of both to look yellow at all. */
export function glowColour(hue: number, alpha = 1): string {
  const yellow = nearness(hue, 98, 50);
  const red = nearness(hue, 25, 35);
  return toRgb(0.905 + 0.04 * yellow + 0.005 * red, 0.066 + 0.02 * yellow - 0.008 * red, hue, alpha);
}

/**
 * Four lights to blend. A logo of one colour glows into the hues beside it, and
 * one with no colour borrows the blue and orange of the Schemes.sg logo.
 */
function lights(hues: number[]): [number, number, number, number] {
  const [a, b, c, d] = hues;
  if (a === undefined) return [255, 62, 255, 255];
  if (b === undefined) return [a, a + 34, a - 34, a];
  return [a, b, c ?? a - 22, d ?? a];
}

const light = (size: string, at: string, hue: number, alpha: number, reach = 68) =>
  `radial-gradient(${size} at ${at} in oklab, ${glowColour(hue, alpha)}, transparent ${reach}%)`;
const paper = (hue: number) => toRgb(0.98, 0.011, hue);
/** Where the logo stands: right of centre, and nearer the edge on phones. */
const LOGO_X = "calc(50% + min(24rem, 38vw))";

/**
 * The header: every colour of the logo as soft light, brightest behind it. Plain
 * CSS, so it costs no image and no script. A browser that cannot blend in OKLab
 * ignores it and keeps the flat `--tint-band` underneath.
 */
export function headerGlow(hues: number[]): string {
  const [a, b, c, d] = lights(hues);
  return [
    light("min(44rem, 80vw) 24rem", `${LOGO_X} 60%`, a, 1),
    light("min(40rem, 90vw) 20rem", "62% -12%", c, 0.95),
    light("min(46rem, 90vw) 20rem", "26% 118%", b, 0.95),
    light("min(38rem, 70vw) 20rem", "2% 0%", d, 0.7),
    paper(a),
  ].join(", ");
}

/** The search block that closes the page, in the same light from below. */
export function closingGlow(hues: number[]): string {
  const [a, b, c] = lights(hues);
  return [
    light("min(46rem, 90vw) 20rem", "8% 120%", a, 0.9),
    light("min(42rem, 90vw) 18rem", "62% 125%", b, 0.85),
    light("min(40rem, 90vw) 20rem", "104% 20%", c, 0.8),
    paper(a),
  ].join(", ");
}

/** The half round behind a cover, in the colours of that scheme's own logo. */
export function coverGlow(hues: number[]): string {
  const [a, b] = lights(hues);
  return [light("120% 100%", "20% 100%", a, 1, 80), light("120% 110%", "100% 20%", b, 0.95, 80), glowColour(a, 0.55)].join(", ");
}
