import { describe, expect, it } from "vitest";
import { logoTint } from "./logo-tint";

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
    for (const hue of [null, ...Array.from({ length: 72 }, (_, i) => i * 5)]) {
      const tint = logoTint(hue);
      for (const ground of [tint["--tint-band"], tint["--tint-strong"]]) {
        expect(contrast(tint["--tint-text"], ground), `text at hue ${hue}`).toBeGreaterThanOrEqual(4.5);
        // The scheme's name is --schemes-blue-900.
        expect(contrast("#042c53", ground), `name at hue ${hue}`).toBeGreaterThanOrEqual(4.5);
      }
      expect(contrast("#ffffff", tint["--tint-text"]), `icon at hue ${hue}`).toBeGreaterThanOrEqual(4.5);
    }
  });
});
