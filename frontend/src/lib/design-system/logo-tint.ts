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
  const chroma = (base: number, less: number) =>
    (base - less * redness).toFixed(3);
  return {
    "--tint-band": `oklch(0.936 ${chroma(0.041, 0.013)} ${hue})`,
    "--tint-strong": `oklch(0.89 ${chroma(0.07, 0.022)} ${hue})`,
    "--tint-text": `oklch(0.36 0.085 ${hue})`,
  };
}

/** A pale light in one hue. Yellow needs more of both to look yellow at all. */
export function glowColour(hue: number, alpha = 1): string {
  const yellow = nearness(hue, 98, 50);
  const red = nearness(hue, 25, 35);
  return `oklch(${(0.905 + 0.04 * yellow + 0.005 * red).toFixed(3)} ${(0.066 + 0.02 * yellow - 0.008 * red).toFixed(3)} ${(hue + 360) % 360} / ${alpha})`;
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
const paper = (hue: number) => `oklch(0.98 0.011 ${hue})`;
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
