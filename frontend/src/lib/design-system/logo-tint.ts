import type { CSSProperties } from "react";

/** Set on an element, then used below it as `bg-(--tint-band)` and so on. */
type LogoTint = CSSProperties &
  Record<"--tint-band" | "--tint-strong" | "--tint-text", string>;

/**
 * Header colours from an agency's logo. Only the hue is the logo's: lightness
 * and strength are ours, so contrast never depends on the logo. Reds get less
 * strength because they read as an alarm sooner than other hues. Without a hue
 * the page uses the Schemes.sg blue.
 */
export function logoTint(hue: number | null): LogoTint {
  if (hue === null) {
    return {
      "--tint-band": "oklch(0.921 0.032 250)",
      "--tint-strong": "var(--schemes-blue-100)",
      "--tint-text": "var(--schemes-blue-800)",
    };
  }
  const fromRed = Math.abs(((hue - 25 + 540) % 360) - 180);
  const redness = Math.max(0, 1 - fromRed / 35);
  const chroma = (base: number, less: number) =>
    (base - less * redness).toFixed(3);
  return {
    "--tint-band": `oklch(0.936 ${chroma(0.041, 0.013)} ${hue})`,
    "--tint-strong": `oklch(0.89 ${chroma(0.07, 0.022)} ${hue})`,
    "--tint-text": `oklch(0.36 0.085 ${hue})`,
  };
}
