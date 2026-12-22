import { renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TEST_API_URL } from "@/test/mocks/handlers";
import { server } from "@/test/mocks/server";
import { markWhatsNewSeen, type WhatsNew } from "@/lib/whats-new";
import { useWhatsNewUnread } from "./use-whats-new-unread";

const navigation = vi.hoisted(() => ({ pathname: "/" }));
vi.mock("next/navigation", () => ({ usePathname: () => navigation.pathname }));

const SEEN_KEY = "schemes-whats-new-seen";

/** Serves `data` and returns a spy counting the requests. */
function serve(data: WhatsNew) {
  const requested = vi.fn();
  server.use(
    http.get(`${TEST_API_URL}/whats_new`, () => {
      requested();
      return HttpResponse.json(data);
    }),
  );
  return requested;
}

const data: WhatsNew = {
  updates: [
    { tag: "v2.0.0", published_at: "2026-11-01T00:00:00Z", entries: [] },
  ],
  new_schemes: [
    {
      scheme_id: "abc",
      scheme: "Eldercare Grant",
      created_at: "2026-11-20T03:00:00+00:00",
    },
  ],
};

afterEach(() => {
  navigation.pathname = "/";
});

describe("useWhatsNewUnread", () => {
  it("shows nothing on a first visit and remembers the visit", () => {
    const fetchSpy = serve(data);

    const { result } = renderHook(() => useWhatsNewUnread());

    expect(result.current).toBe(false);
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(Number(localStorage.getItem(SEEN_KEY))).toBeGreaterThan(0);
  });

  it("shows the dot when a scheme was added after the last visit", async () => {
    markWhatsNewSeen(Date.parse("2026-11-10T00:00:00Z"));
    serve(data);

    const { result } = renderHook(() => useWhatsNewUnread());

    await waitFor(() => expect(result.current).toBe(true));
  });

  it("counts an update from when it reached the site, not its release date", async () => {
    markWhatsNewSeen(Date.parse("2026-11-21T00:00:00Z"));
    serve({
      updates: [
        {
          tag: "v2.1.0",
          published_at: "2026-11-20T00:00:00Z",
          added_at: "2026-11-22T02:00:00+00:00",
          entries: [],
        },
      ],
      new_schemes: [],
    });

    const { result } = renderHook(() => useWhatsNewUnread());

    await waitFor(() => expect(result.current).toBe(true));
  });

  it("counts a scheme from the reindex that made it searchable", async () => {
    markWhatsNewSeen(Date.parse("2026-11-25T00:00:00Z"));
    serve({
      updates: [],
      new_schemes: [
        {
          scheme_id: "late",
          scheme: "Approved before the visit, indexed after it",
          created_at: "2026-11-24T00:00:00Z",
          added_on: "2026-12-01T08:40:00+00:00",
        },
      ],
    });

    const { result } = renderHook(() => useWhatsNewUnread());

    await waitFor(() => expect(result.current).toBe(true));
  });

  it("stays clear when nothing changed since the last visit", async () => {
    markWhatsNewSeen(Date.parse("2026-11-21T00:00:00Z"));
    const fetchSpy = serve(data);

    const { result } = renderHook(() => useWhatsNewUnread());

    await waitFor(() => expect(fetchSpy).toHaveBeenCalled());
    expect(result.current).toBe(false);
  });

  it("clears once the visitor has opened the page", async () => {
    markWhatsNewSeen(Date.parse("2026-11-10T00:00:00Z"));
    serve(data);
    const { result, rerender } = renderHook(() => useWhatsNewUnread());
    await waitFor(() => expect(result.current).toBe(true));

    navigation.pathname = "/whats-new";
    rerender();
    expect(result.current).toBe(false);

    markWhatsNewSeen(Date.parse("2026-11-21T00:00:00Z"));
    navigation.pathname = "/about";
    rerender();
    expect(result.current).toBe(false);
  });
});
