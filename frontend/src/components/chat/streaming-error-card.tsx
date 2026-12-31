"use client";

import {
  productButtonCompact,
  productButtonOutlineBlue,
  productButtonOutlineNeutral,
} from "@/lib/design-system/product-styles";
import { Trans, useLingui } from "@lingui/react/macro";

type StreamingErrorCardProps = {
  message?: string;
  /** Some of the answer had streamed before it failed. */
  answerStarted: boolean;
  onRetry: () => void;
  onNewChat: () => void;
};

export function StreamingErrorCard({
  message,
  answerStarted,
  onRetry,
  onNewChat,
}: StreamingErrorCardProps) {
  const { t } = useLingui();
  const displayMessage = message ?? t({ message: "Send your question again.", comment: "Default error message when the chat stream fails" });

  return (
    <div
      role="alert"
      // On a short phone it scrolls, so the message box and the line under it stay on screen.
      className="mx-4 mb-2 min-h-30 overflow-y-auto rounded-xl border border-(--schemes-status-alert-border) bg-(--schemes-status-alert-bg) p-3 text-sm text-(--schemes-status-alert-text)"
    >
      <p className="font-semibold">
        {answerStarted ? (
          <Trans comment="Error card heading when the chat response fails">The answer stopped partway</Trans>
        ) : (
          <Trans comment="Error card heading when the chat turn failed before any answer appeared">No answer came through</Trans>
        )}
      </p>
      <p className="mt-1 text-(--schemes-muted)">{displayMessage}</p>
      <div className="mt-3 flex flex-wrap gap-2">
        <button
          type="button"
          onClick={onRetry}
          className={`${productButtonOutlineBlue} ${productButtonCompact}`}
        >
          <Trans comment="Button in the chat error card: send the same question again">Try again</Trans>
        </button>
        <button
          type="button"
          onClick={onNewChat}
          className={`${productButtonOutlineNeutral} ${productButtonCompact}`}
        >
          <Trans comment="Button in the error card to start a new conversation">Start new chat</Trans>
        </button>
      </div>
    </div>
  );
}
