import clsx from "clsx";
import Image from "next/image";
import { useState } from "react";

// px is passed to next/image so the raster is requested at the size it renders.
const SIZES = {
  sm: { tile: "h-10 w-10 p-1", px: 40, initials: "text-sm" },
  md: { tile: "h-16 w-16 p-1.5", px: 64, initials: "text-xl" },
  lg: { tile: "h-20 w-20 p-2", px: 80, initials: "text-2xl" },
  /** A cover on the similar schemes shelf. */
  cover: { tile: "size-28 p-3 sm:size-31", px: 124, initials: "text-3xl" },
  /** Fills its column at the top of a scheme page. */
  hero: { tile: "aspect-square w-full p-6", px: 272, initials: "text-6xl" },
} as const;

export default function SchemeLogo({
  agency,
  image,
  size = "md",
  onDark = false,
  className,
}: {
  agency: string;
  image?: string;
  size?: keyof typeof SIZES;
  /** For a white logo on a transparent ground, which a white tile would hide. */
  onDark?: boolean;
  className?: string;
}) {
  const [imageError, setImageError] = useState(
    image === undefined || image === "",
  );

  const [loaded, setLoaded] = useState(false);

  // Every logo sits in the same calm white tile (border, radius, inner padding)
  // so wildly different source logos — full-colour lockups, tiny marks, mono-
  // grams — read as a uniform, curated row instead of a ransom note.
  const { tile: tileSize, px, initials: initialsSize } = SIZES[size];
  const tile = clsx(
    "relative flex shrink-0 items-center justify-center overflow-hidden rounded-lg border border-(--schemes-border)",
    onDark && !imageError ? "bg-(--schemes-blue-900)" : "bg-white",
    tileSize,
    className,
  );
  // A logo that loads or fails before hydration never reaches onError.
  const settle = (img: HTMLImageElement | null) => {
    // Firefox reports no width for a good SVG that states no size.
    if (!img?.complete) return;
    if (/\.svg(?:\?|$)/i.test(img.src)) return setLoaded(true);
    if (img.naturalWidth === 0) return setImageError(true);
    setLoaded(true);
    // A favicon stretched to a large tile is a blur, so none grows past twice its size.
    img.style.maxWidth = `${img.naturalWidth * 2}px`;
  };

  // "Ministry of Health" is MH, not MO.
  const initials = agency
    .split(" ")
    .filter((word) => /^[\p{L}\p{N}]/u.test(word) && !/^(?:of|the|and|for|in)$/i.test(word))
    .slice(0, 2)
    .map((w) => w[0])
    .join("")
    .toUpperCase();
  const initialsStyle = clsx(
    initialsSize,
    "font-semibold",
    onDark && !imageError ? "text-white" : "text-(--schemes-blue-600)",
  );

  if (!imageError && image) {
    return (
      <div className={tile}>
        {/* Some logo hosts stall for many seconds. The CSS delay keeps this out
            of sight when they answer promptly. */}
        {!loaded && (
          <span
            aria-hidden="true"
            className={clsx(initialsStyle, "schemes-logo-waiting absolute inset-0 flex items-center justify-center")}
          >
            {initials}
          </span>
        )}
        <Image
          ref={settle}
          onLoad={(event) => settle(event.currentTarget)}
          className="h-full w-full object-contain"
          src={image}
          alt={`${agency} image`}
          width={px}
          height={px}
          unoptimized
          onError={() => setImageError(true)}
        />
      </div>
    );
  }
  return <div className={clsx(tile, initialsStyle)}>{initials}</div>;
}
