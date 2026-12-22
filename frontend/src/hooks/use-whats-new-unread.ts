"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import {
  getWhatsNew,
  latestChange,
  markWhatsNewSeen,
  readWhatsNewSeen,
} from "@/lib/whats-new";

/**
 * Whether a returning visitor has updates or schemes they have not seen. A first
 * visit counts as caught up: none of it is news to someone who just arrived.
 */
export function useWhatsNewUnread(): boolean {
  const pathname = usePathname();
  const [latest, setLatest] = useState(0);

  useEffect(() => {
    if (readWhatsNewSeen() === null) {
      markWhatsNewSeen(Date.now());
      return;
    }
    let live = true;
    getWhatsNew().then(
      (data) => live && setLatest(latestChange(data)),
      () => {}, // the dot is optional; a failed fetch just leaves it off
    );
    return () => {
      live = false;
    };
  }, []);

  // Read on every render, so the dot clears after a visit to the page without a refetch.
  return pathname !== "/whats-new" && latest > (readWhatsNewSeen() ?? Infinity);
}
