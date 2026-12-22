import type { Locale } from "@/lib/landing-i18n";

export type WhatsNewEntry = {
  kind: "new" | "improved" | "fixed";
  title: Partial<Record<Locale, string>>;
  body: Partial<Record<Locale, string>>;
  /** GitHub pull request or issue numbers the release notes cite for this change. */
  refs?: number[];
};

export type WhatsNewUpdate = {
  tag: string;
  published_at: string;
  /** When the update reached the site, which can be a day after the release. */
  added_at?: string;
  entries: WhatsNewEntry[];
};

export type NewScheme = {
  scheme_id: string;
  scheme: string;
  agency?: string;
  summary?: string;
  scheme_type?: string[];
  created_at: string;
  /** When the weekly reindex made it searchable: the date shown on the page. */
  added_on?: string;
};

export type WhatsNew = {
  updates: WhatsNewUpdate[];
  new_schemes: NewScheme[];
  /** When the scheme search index was last refreshed. */
  schemes_updated_at?: string | null;
};

const SEEN_KEY = "schemes-whats-new-seen";

export async function getWhatsNew(): Promise<WhatsNew> {
  const res = await fetch(`${process.env.NEXT_PUBLIC_API_BASE_URL}/whats_new`);
  if (!res.ok)
    throw new Error(`What's new fetch failed with status ${res.status}`);
  return res.json();
}

/** When the newest update or scheme reached the site, in ms since the epoch; 0 for none. */
export function latestChange({ updates, new_schemes }: WhatsNew): number {
  const times = [
    ...updates.map((u) => Date.parse(u.added_at ?? u.published_at)),
    ...new_schemes.map((s) => Date.parse(s.added_on ?? s.created_at)),
  ];
  return Math.max(0, ...times.filter(Number.isFinite));
}

/** When the visitor last caught up, or null on their first visit. */
export function readWhatsNewSeen(): number | null {
  try {
    const saved = localStorage.getItem(SEEN_KEY);
    return saved === null ? null : Number(saved);
  } catch {
    return null; // storage blocked: treat every visit as the first, so no dot
  }
}

/**
 * Marks everything the page showed as seen, and only that: anything newer than this
 * response (it can be an hour old in the browser cache) still lights the dot later.
 */
export function markWhatsNewCaughtUp(data: WhatsNew) {
  markWhatsNewSeen(Math.max(readWhatsNewSeen() ?? 0, latestChange(data)));
}

export function markWhatsNewSeen(time: number) {
  try {
    localStorage.setItem(SEEN_KEY, String(time));
  } catch {
    // storage blocked: nothing to remember
  }
}
