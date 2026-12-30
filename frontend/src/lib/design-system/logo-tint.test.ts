import { describe, expect, it } from "vitest";
import { closingGlow, coverGlow, glowColour, headerGlow, logoTint } from "./logo-tint";

/** The two theme colours a page without a logo colour uses, from globals.css. */
const THEME: Record<string, string> = {
  "var(--schemes-blue-100)": "#b5d4f4",
  "var(--schemes-blue-800)": "#0c447c",
};

/** Relative luminance of an `oklch(L C H)`, `rgb(R G B / A)` or hex colour, from the published OKLab and WCAG formulas. */
function luminance(token: string) {
  const colour = THEME[token] ?? token;
  if (!colour.startsWith("oklch")) {
    const bytes = colour.startsWith("#") ? [1, 3, 5].map((i) => parseInt(colour.slice(i, i + 2), 16)) : colour.match(/[\d.]+/g)!.map(Number);
    const [r, g, b] = bytes.slice(0, 3).map((byte) => {
      const c = byte / 255;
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
  /** Which of these hues a glow is made of, in the order it draws them. */
  const huesIn = (glow: string, hues: number[]) =>
    [...glow.matchAll(/rgb\((\S+ \S+ \S+) \/ /g)].flatMap(([, colour]) => hues.filter((hue) => glowColour(hue).startsWith(`rgb(${colour} `)));

  it("uses the logo's own colours, with the main one behind the logo", () => {
    expect(huesIn(headerGlow([260, 130, 25, 90]), [260, 130, 25, 90])).toEqual([260, 25, 130, 90]);
    expect(huesIn(coverGlow([260, 130]), [260, 130])).toEqual([260, 130, 260]);
  });

  it("gives a logo of one colour that colour and the hues beside it, across 0 degrees too", () => {
    expect(huesIn(headerGlow([10]), [10, 44, 336])).toEqual([10, 336, 44, 10]);
  });

  it("borrows the blue and orange of our own logo when a logo has no colour", () => {
    expect(huesIn(headerGlow([]), [255, 62])).toEqual([255, 255, 62, 255]);
    expect(huesIn(closingGlow([]), [255, 62])).toEqual([255, 62, 255]);
  });

  it("only uses colours every screen can show, because Chrome draws the rest with cyan edges", () => {
    for (const glow of [headerGlow([10]), closingGlow([320, 200]), coverGlow([350])]) {
      expect(glow).not.toMatch(/oklch|NaN/);
      expect([...glow.matchAll(/rgb\((\d+) (\d+) (\d+) \//g)].flat().slice(1).filter((part) => /^\d+$/.test(part)).every((byte) => Number(byte) <= 255)).toBe(true);
    }
  });
});
