import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { catalogScheme } from "@/test/fixtures/catalog";

const fetchWithAuth = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api", () => ({ fetchWithAuth }));

import { getCatalogSchemes, getSchemesCategory, streamChat } from "./schemes";

const configuredApiUrl = process.env.NEXT_PUBLIC_API_BASE_URL;

beforeEach(() => {
  process.env.NEXT_PUBLIC_API_BASE_URL = "https://api.test";
  fetchWithAuth.mockReset();
  vi.stubGlobal("fetch", vi.fn());
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  vi.spyOn(console, "log").mockImplementation(() => undefined);
});

afterEach(() => {
  process.env.NEXT_PUBLIC_API_BASE_URL = configuredApiUrl;
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("scheme API", () => {
  it("normalizes category and cursor parameters for catalog loading", async () => {
    vi.mocked(fetch).mockResolvedValue(
      Response.json({
        data: [catalogScheme],
        total_count: 1,
        has_more: true,
        next_cursor: "catalog-cursor-2",
      }),
    );

    await expect(
      getSchemesCategory("Financial+Assistance", "catalog-cursor-1"),
    ).resolves.toEqual({
      schemes: [expect.objectContaining({ schemeId: "test-support-scheme" })],
      nextCursor: "catalog-cursor-2",
      total: 1,
    });
    expect(String(vi.mocked(fetch).mock.calls[0][0])).toBe(
      "https://api.test/catalog?limit=20&category=Financial+Assistance&cursor=catalog-cursor-1",
    );
  });

  it("repeats category and area parameters for a combined catalog filter", async () => {
    vi.mocked(fetch).mockResolvedValue(
      Response.json({ data: [], total_count: 0, has_more: false }),
    );

    await getCatalogSchemes({
      categories: ["Education", "Financial+Assistance"],
      areas: ["BEDOK", " "],
    });

    expect(String(vi.mocked(fetch).mock.calls[0][0])).toBe(
      "https://api.test/catalog?limit=20&category=Education&category=Financial+Assistance&area=BEDOK",
    );
  });

  it("returns a stable empty state when a catalog request fails", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response(null, { status: 404 }));

    await expect(getSchemesCategory("Support")).resolves.toEqual({
      schemes: [],
      nextCursor: "",
      total: 0,
    });
  });
});

describe("chat streaming", () => {
  it("delivers streamed events in order and closes after the done marker", async () => {
    const encoder = new TextEncoder();
    let streamCancelled = false;
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode('data: {"type":"text","data":{"text":"hello"}}\n\n'),
        );
        controller.enqueue(encoder.encode("data: [DONE]\n\n"));
      },
      cancel() {
        streamCancelled = true;
      },
    });
    fetchWithAuth.mockResolvedValue(new Response(body));
    const lifecycle: string[] = [];

    await streamChat(
      "help me",
      {
        onStart: () => lifecycle.push("start"),
        onEvent: (event) => lifecycle.push(event.type),
        onError: () => lifecycle.push("error"),
        onEnd: () => lifecycle.push("end"),
      },
      "session-123",
    );

    expect(lifecycle).toEqual(["start", "text", "done", "end"]);
    expect(streamCancelled).toBe(true);
    expect(JSON.parse(fetchWithAuth.mock.calls[0][1].body)).toEqual({
      message: "help me",
      sessionID: "session-123",
    });
  });

  it("reports a stream that closes before the done marker as an error", async () => {
    // #528: Cloud Run cuts the response at its timeout with no event at all.
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          new TextEncoder().encode(
            'data: {"type":"status","data":{"phase":"session_started"}}\n\n',
          ),
        );
        controller.close();
      },
    });
    fetchWithAuth.mockResolvedValue(new Response(body));
    const lifecycle: string[] = [];

    await streamChat("help me", {
      onEvent: (event) => lifecycle.push(event.type),
      onError: () => lifecycle.push("error"),
      onEnd: () => lifecycle.push("end"),
    });

    expect(lifecycle).toEqual(["status", "error", "end"]);
  });

  it("ends the stream on a server error event without a second error", async () => {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          new TextEncoder().encode(
            'data: {"type":"error","data":{"reason":"timeout"}}\n\n',
          ),
        );
        controller.close();
      },
    });
    fetchWithAuth.mockResolvedValue(new Response(body));
    const lifecycle: string[] = [];

    await streamChat("help me", {
      onEvent: (event) => lifecycle.push(`event:${event.type}`),
      onError: () => lifecycle.push("onError"),
      onEnd: () => lifecycle.push("end"),
    });

    expect(lifecycle).toEqual(["event:error", "end"]);
  });

  it("treats cancellation as recovery instead of a stream error", async () => {
    fetchWithAuth.mockRejectedValue(
      new DOMException("The operation was aborted", "AbortError"),
    );
    const onError = vi.fn();
    const onEnd = vi.fn();

    await streamChat("cancel me", { onEvent: vi.fn(), onError, onEnd });

    expect(onError).not.toHaveBeenCalled();
    expect(onEnd).toHaveBeenCalledOnce();
  });
});
