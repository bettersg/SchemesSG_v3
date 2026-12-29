import { describe, expect, it } from "vitest";
import { closingGlow, coverGlow, glowColour, headerGlow, logoTint } from "./logo-tint";

/** The two theme colours a page without a logo colour uses, from globals.css. */
const THEME: Record<string, string> = {
  "var(--schemes-blue-100)": "#b5d4f4",
  "var(--schemes-blue-800)": "#0c447c",
};

/** Relative luminance of an `oklch(L C H)` or hex colour, from the published OKLab and WCAG formulas. */
function luminance(token: string) {
  const colour = THEME[token] ?? token;
  if (colour.startsWith("#")) {
    const [r, g, b] = [1, 3, 5].map((i) => {
      const c = parseInt(colour.slice(i, i + 2), 16) / 255;
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  const [L, C, H] = colour.match(/[\d.]+/g)!.map(Number);
  const a = C * Math.cos((H * Math.PI) / 180);
  const b = C * Math.sin((H * Math.PI) / 180);
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  const clamp = (value: number) => Math.min(1, Math.max(0, value));
  return (
    0.2126 * clamp(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s) +
    0.7152 * clamp(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s) +
    0.0722 * clamp(-0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s)
  );
}

const contrast = (one: string, two: string) => {
  const [light, dark] = [luminance(one), luminance(two)].sort((a, b) => b - a);
  return (light + 0.05) / (dark + 0.05);
};

describe("logoTint", () => {
  it("keeps text readable on the header whatever colour the logo is", () => {
    const everyHue = Array.from({ length: 72 }, (_, i) => i * 5);
    // Any two colours can meet in one logo, so text of one stands on the light of the rest.
    const glows = everyHue.map((hue) => glowColour(hue));
    for (const hue of [undefined, ...everyHue]) {
      const tint = logoTint(hue === undefined ? [] : [hue]);
      for (const ground of [tint["--tint-band"], tint["--tint-strong"], ...glows]) {
        expect(contrast(tint["--tint-text"], ground), `text at hue ${hue}`).toBeGreaterThanOrEqual(4.5);
        // The scheme's name is --schemes-blue-900.
        expect(contrast("#042c53", ground), `name at hue ${hue}`).toBeGreaterThanOrEqual(4.5);
      }
      expect(contrast("#ffffff", tint["--tint-text"]), `icon at hue ${hue}`).toBeGreaterThanOrEqual(4.5);
    }
  });
});

describe("the glow", () => {
  const huesIn = (glow: string) => [...glow.matchAll(/oklch\(\S+ \S+ ([\d.]+) \/ /g)].map((match) => Number(match[1]));

  it("uses the logo's own colours, with the main one behind the logo", () => {
    expect(huesIn(headerGlow([260, 130, 25, 90]))).toEqual([260, 25, 130, 90]);
    expect(huesIn(coverGlow([260, 130]))).toEqual([260, 130, 260]);
  });

  it("stays near the only colour of a logo that has one, across 0 degrees too", () => {
    for (const hue of huesIn(headerGlow([10]))) {
      expect(Math.min(Math.abs(hue - 10), 360 - Math.abs(hue - 10))).toBeLessThanOrEqual(34);
    }
  });

  it("borrows the blue and orange of our own logo when a logo has no colour", () => {
    expect(new Set([...huesIn(headerGlow([])), ...huesIn(closingGlow([]))])).toEqual(new Set([255, 62]));
  });
});
