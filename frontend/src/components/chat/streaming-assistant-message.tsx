"use client";

import { ChatMarkdown } from "./chat-markdown";
import { MessageEntrance } from "./message-entrance";

type StreamingAssistantMessageProps = {
  text: string;
};

export function StreamingAssistantMessage({
  text,
}: StreamingAssistantMessageProps) {
  if (!text.trim()) return null;

  return (
    <MessageEntrance
      aria-live="polite"
      className="w-full max-w-full break-words text-sm leading-relaxed text-(--schemes-ink-soft)"
    >
      <ChatMarkdown text={text} />
    </MessageEntrance>
  );
}
