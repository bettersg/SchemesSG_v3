"use client";

import { motion } from "framer-motion";
import { Trans } from "@lingui/react/macro";
import { cn } from "@/lib/utils";
import Image from "next/image";
import {
  cssTransition,
  motionPreset,
  transition,
  viewport,
} from "@/lib/design-system/motion";

// Their real proportions, so the rows wrap the same before and after they load.
const featuredLogos = [
  { name: "Channel NewsAsia", src: "/landing/featured/cna-logo.svg", width: 230, height: 100 },
  { name: "Lianhe Zaobao", src: "/landing/featured/lianhe-zaobao-logo.svg", width: 230, height: 100 },
  { name: "Money FM", src: "/landing/featured/moneyfm-logo.svg", width: 230, height: 100 },
  { name: "Better.sg", src: "/landing/featured/bettersg-logo.svg", width: 300, height: 75 },
  { name: "Sengkang Town Council", src: "/landing/featured/sengkang-logo.svg", width: 230, height: 100 },
  { name: "Hatch", src: "/landing/featured/hatch-logo.png", width: 64, height: 64 },
];

const partnerLogos = [
  {
    name: "Singapore Association of Social Workers",
    src: "/landing/featured/sasw.png", width: 100, height: 100,
  },
  { name: "Care Corner Singapore", src: "/landing/featured/carecorner.png", width: 559, height: 294 },
  {
    name: "CareCompass",
    src: "/landing/featured/carecompass.png", width: 120, height: 120,
    href: "https://carecompass.sg",
    showLabel: true,
  },
];

export function FeaturedSection() {

  return (
    <section className="border-t border-neutral-200/60 bg-neutral-50 py-14 px-6">
      <motion.div
        className="mx-auto max-w-5xl"
        initial={motionPreset.fadeInUpSm.initial}
        whileInView={motionPreset.fadeInUpSm.animate}
        viewport={viewport.close}
        transition={transition.entrance}
      >
        <p className="text-center text-sm font-medium uppercase tracking-widest text-neutral-400 mb-10">
          <Trans comment="Section header above logos of media outlets">Featured on</Trans>
        </p>
        <div className="flex flex-wrap items-center justify-center gap-x-4 gap-y-8 md:gap-x-8">
          {featuredLogos.map((logo) => (
            <Image
              key={logo.name}
              src={logo.src}
              alt={logo.name}
              width={logo.width}
              height={logo.height}
              unoptimized
              className={cn(
                "w-auto object-contain",
                cssTransition.opacityState,
                logo.name === "Better.sg" ? "h-10 md:h-11" : "h-14 md:h-16",
              )}
            />
          ))}
        </div>

        <div className="mt-10 pt-10 border-t border-neutral-100">
          <p className="text-center text-sm font-medium uppercase tracking-widest text-neutral-400 mb-10">
            <Trans comment="Section header above partner organization logos">Our partners</Trans>
          </p>
          <div className="flex flex-wrap items-center justify-center gap-x-12 gap-y-8">
            {partnerLogos.map((logo) => {
              const content = logo.showLabel ? (
                <span className="flex items-center gap-2.5">
                  <Image
                    src={logo.src}
                    alt={logo.name}
                    width={logo.width}
                    height={logo.height}
                    unoptimized
                    className={`${cssTransition.opacityState} h-7 w-auto object-contain`}
                  />
                  <span className="text-base md:text-lg font-semibold text-neutral-700">
                    {logo.name}
                  </span>
                </span>
              ) : (
                <Image
                  src={logo.src}
                  alt={logo.name}
                  width={logo.width}
                  height={logo.height}
                  unoptimized
                  className={`${cssTransition.opacityState} h-14 md:h-16 w-auto object-contain`}
                />
              );
              return logo.href ? (
                <a
                  key={logo.name}
                  href={logo.href}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={logo.name}
                >
                  {content}
                </a>
              ) : (
                <span key={logo.name}>{content}</span>
              );
            })}
          </div>
        </div>
      </motion.div>
    </section>
  );
}
