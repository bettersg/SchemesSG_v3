import { useRef, useState, type Dispatch, type SetStateAction } from "react";
import { fetchWithAuth } from "@/lib/api";
import type { Message } from "@/types/chat";

export type Rating = "up" | "down";

/** A rating that hasn't reached the server: on its way (null removes it), or not saved. */
export type RatingSave =
  | { status: "saving"; rating: Rating | null }
  | { status: "failed" };

async function saveRating(
  sessionId: string,
  messageIndex: number,
  rating: Rating | null,
): Promise<boolean> {
  if (!sessionId) return false;
  try {
    const response = await fetchWithAuth(
      `${process.env.NEXT_PUBLIC_API_BASE_URL}/feedback`,
      {
        method: "POST",
        body: JSON.stringify({ source: "chat", sessionId, messageIndex, rating }),
        signal: AbortSignal.timeout(15_000),
      },
    );
    return response.ok;
  } catch {
    return false;
  }
}

/**
 * Saves the thumbs on chat answers. A message gets its rating only once that
 * has saved. Used by ChatProvider, because the thumbs themselves come and go
 * with the chat tab and the page while a save is running.
 */
export function useMessageRatings(
  messages: Message[],
  setMessages: Dispatch<SetStateAction<Message[]>>,
  sessionId: string,
) {
  const [saves, setSaves] = useState<Record<string, RatingSave | undefined>>({});
  // The last choice for each answer being saved. A ref, so a tap just as a save
  // ends, before the next render, can't be lost.
  const wantedRef = useRef(new Map<string, Rating | null>());
  // The session keeps a slow save of an old chat away from the new one.
  const keyOf = (index: number) => `${sessionId}:${index}`;

  const tapThumb = async (index: number, thumb: Rating) => {
    const message = messages[index];
    if (message?.type !== "bot") return;
    const key = keyOf(index);
    const wanted = wantedRef.current;
    const isSaving = wanted.has(key);
    const shown = isSaving ? wanted.get(key) : message.rating;
    // The second half of a double tap.
    if (isSaving && thumb === (shown ?? message.rating)) return;

    const next = thumb === shown ? null : thumb;
    wanted.set(key, next);
    setSaves((prev) => ({ ...prev, [key]: { status: "saving", rating: next } }));
    if (isSaving) return;

    // One save at a time, so two can't land in the wrong order. If they change
    // their mind during one, the last choice is saved after it.
    let sent: Rating | null;
    let saved: boolean;
    do {
      sent = wanted.get(key) ?? null;
      saved = await saveRating(sessionId, index, sent);
      if (saved) {
        const rating = sent ?? undefined;
        setMessages((prev) =>
          prev.map((current, i) =>
            // A new chat may have replaced the messages meanwhile.
            i === index && current.type === "bot" && current.text === message.text
              ? { ...current, rating }
              : current,
          ),
        );
      }
    } while (wanted.get(key) !== sent);
    wanted.delete(key);
    setSaves((prev) => ({ ...prev, [key]: saved ? undefined : { status: "failed" } }));
  };

  return { tapThumb, ratingSave: (index: number) => saves[keyOf(index)] };
}
