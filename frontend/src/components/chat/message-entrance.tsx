"use client";

import { motion } from "framer-motion";
import { cn } from "@/lib/utils";
import { motionPreset, transition } from "@/lib/design-system/motion";

type MessageEntranceProps = {
  children: React.ReactNode;
  className?: string;
  "aria-live"?: React.AriaAttributes["aria-live"];
  role?: React.AriaRole;
  /** False renders in place, for content the user has already seen. */
  appear?: boolean;
};

export function MessageEntrance({
  children,
  className,
  "aria-live": ariaLive,
  role,
  appear = true,
}: MessageEntranceProps) {
  return (
    <motion.div
      initial={appear ? motionPreset.fadeInUpXs.initial : false}
      animate={motionPreset.fadeInUpXs.animate}
      transition={transition.state}
      className={cn(className)}
      aria-live={ariaLive}
      role={role}
    >
      {children}
    </motion.div>
  );
}
