"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Button, Popover } from "@heroui/react";
import {
  Check,
  Copy,
  MessageSquareText,
  MoreHorizontal,
  Pencil,
  PlusCircle,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";
import { cn } from "@/lib/utils";
import type { Rating, RatingSave } from "@/hooks/use-message-ratings";
import { timeout as motionTimeout } from "@/lib/design-system/motion";
import { Trans, useLingui } from "@lingui/react/macro";

type RatingActionsProps = {
  text: string;
  rating?: Rating;
  /** Ask in words whether the answer helped, beside clearer thumbs. */
  ask?: boolean;
  /** The change to the rating that is being saved, or that failed to. */
  save?: RatingSave;
  onThumb: (thumb: Rating) => void;
  className?: string;
};

type FeedbackPromptProps =
  | ({ variant: "rating" } & RatingActionsProps)
  | {
      variant: "correction";
      schemeId: string;
      schemeName: string;
      className?: string;
    }
  | {
      variant: "contribution";
      className?: string;
    };

// Compact ghost icon button for the per-response action row (thumbs/copy/more).
// Hover needs a mouse: on a phone it sticks after a tap, and a thumb whose
// rating didn't save would still look chosen.
const actionButtonBase =
  "inline-flex size-11 items-center justify-center rounded-lg text-(--schemes-muted) transition-[background-color,color] pointer-fine:hover:bg-(--schemes-blue-50) pointer-fine:hover:text-(--schemes-blue-600) focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-(--schemes-blue-400) lg:pointer-fine:size-8";

function RatingActions({
  text,
  rating,
  ask = false,
  save,
  onThumb,
  className,
}: RatingActionsProps) {
  const { t } = useLingui();
  const [copied, setCopied] = useState(false);
  const failed = save?.status === "failed";
  const isSaving = save?.status === "saving";
  const shownRating = isSaving ? save.rating : rating;

  // The failure words can take a line of their own, below the visible chat. The
  // scroll margin clears the list's fade and its arrow to the latest answer.
  // Someone who has scrolled past the row by then keeps their place.
  const rowRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const row = rowRef.current;
    if (!failed || !row) return;
    const observer = new IntersectionObserver(([entry]) => {
      observer.disconnect();
      const topInView =
        entry.isIntersecting &&
        entry.intersectionRect.top === entry.boundingClientRect.top;
      if (topInView) row.scrollIntoView({ block: "nearest" });
    });
    observer.observe(row);
    return () => observer.disconnect();
  }, [failed]);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), motionTimeout.copiedResetMs);
    } catch {
      // Clipboard can be unavailable (insecure context / permissions); fail quietly.
    }
  };

  const question = t({
    message: "Was this answer helpful?",
    comment:
      "Small text beside the thumbs-up and thumbs-down buttons under a chat answer. Keep it short: it shares one line with four buttons on a phone",
  });
  let result = "";
  if (failed) {
    result = t({
      message: "Rating not\u00a0saved. Try again.",
      comment:
        "Takes the place of 'Was this answer helpful?' when the thumbs rating couldn't be saved. Keep it short",
    });
  } else if (ask && rating && !isSaving) {
    result = t({
      message: "Thank you.",
      comment:
        "Takes the place of 'Was this answer helpful?' once the thumbs rating is saved",
    });
  }

  const thumbs = [
    {
      value: "up",
      Icon: ThumbsUp,
      label: t({ message: "Helpful", comment: "Thumbs-up button tooltip and aria label" }),
    },
    {
      value: "down",
      Icon: ThumbsDown,
      label: t({ message: "Not helpful", comment: "Thumbs-down button tooltip and aria label" }),
    },
  ] as const;

  return (
    <div
      ref={rowRef}
      role="group"
      aria-label={ask ? question : t`Response actions`}
      className={cn(
        "flex w-fit scroll-mb-16 flex-wrap items-center gap-x-1.5 gap-y-1",
        className,
      )}
    >
      {/* The question and the result share one grid cell. The result takes the
          question's width and wraps inside it, so the thumbs stay in place. */}
      <div
        className={cn(
          // Tight, so two lines of a longer language still fit beside a button.
          "grid grow items-center text-xs leading-tight! text-balance text-(--schemes-muted)",
          !ask && "order-last",
        )}
      >
        {ask && (
          <span className={cn("[grid-area:1/1]", result && "invisible")}>
            {question}
          </span>
        )}
        {/* Not role="status": the schemes panel owns the page's only one. */}
        <span
          aria-live="polite"
          className={cn(
            "[grid-area:1/1]",
            // Two lines of Chinese or Tamil are taller than a 32px button.
            ask && "w-0 min-w-full lg:pointer-fine:-my-2",
            failed && "text-(--schemes-status-alert-text)",
          )}
        >
          {result}
        </span>
      </div>
      <div className="flex flex-wrap gap-0.5 md:gap-1">
        {thumbs.map(({ value, Icon, label }) => (
          <button
            key={value}
            type="button"
            onClick={() => onThumb(value)}
            aria-label={label}
            aria-pressed={shownRating === value}
            title={label}
            className={cn(
              actionButtonBase,
              ask && "border border-(--schemes-border-neutral) bg-white",
              shownRating === value &&
                "border-(--schemes-blue-100) bg-(--schemes-blue-50) text-(--schemes-blue-600)",
            )}
          >
            <Icon
              size={ask ? 18 : 15}
              strokeWidth={2}
              className="shrink-0"
              fill={shownRating === value ? "currentColor" : "none"}
            />
          </button>
        ))}
        <button
          type="button"
          onClick={handleCopy}
          aria-label={copied ? t`Copied` : t`Copy response`}
          title={copied ? t`Copied` : t`Copy`}
          className={actionButtonBase}
        >
          {copied ? (
            <Check
              size={15}
              strokeWidth={2}
              className="shrink-0 text-(--schemes-blue-600)"
            />
          ) : (
            <Copy size={15} strokeWidth={2} className="shrink-0" />
          )}
        </button>
        <Popover>
          <Button
            variant="ghost"
            aria-label={t({ message: "More actions", comment: "Button to show additional feedback options" })}
            className={cn(
              actionButtonBase,
              "min-h-0 min-w-0 border-0 bg-transparent p-0 [&_svg]:size-[15px]",
            )}
          >
            {/* Explicit h/w (not just size prop): HeroUI's Button theme otherwise
                resizes the SVG, and Firefox can collapse it to 0 without intrinsic
                dimensions, hiding the icon. */}
            <MoreHorizontal className="size-[15px] shrink-0" strokeWidth={2} />
          </Button>
          <Popover.Content
            placement="bottom start"
            className="z-50 w-44 rounded-xl border border-(--schemes-border) bg-(--schemes-surface) p-1 shadow-sm"
          >
            <Popover.Dialog className="m-0 flex flex-col p-0 outline-none">
              <Link
                href={{
                  pathname: "/feedback",
                  query: {
                    source: "chat",
                    ...(rating
                      ? {
                          sentiment: rating === "up" ? "positive" : "negative",
                        }
                      : {}),
                  },
                }}
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-(--schemes-ink-soft) no-underline transition-colors hover:bg-(--schemes-blue-50) hover:text-(--schemes-blue-900)"
              >
                <MessageSquareText
                  size={15}
                  strokeWidth={2}
                  className="shrink-0"
                />
                <Trans comment="Menu item in the message actions popover">Give feedback</Trans>
              </Link>
            </Popover.Dialog>
          </Popover.Content>
        </Popover>
      </div>
    </div>
  );
}

export default function FeedbackPrompt(props: FeedbackPromptProps) {
  if (props.variant === "rating") {
    return <RatingActions {...props} />;
  }

  if (props.variant === "correction") {
    return (
      <Link
        href={{
          pathname: "/feedback",
          query: {
            source: "scheme",
            schemeId: props.schemeId,
            scheme: props.schemeName,
          },
        }}
        target="_blank"
        rel="noopener noreferrer"
        className={cn(
          "inline-flex min-h-11 w-fit items-center gap-2 rounded-lg border border-(--schemes-blue-100) bg-white px-3 py-2 text-sm font-semibold text-(--schemes-blue-600) no-underline transition-[background-color,border-color,color] hover:bg-(--schemes-blue-50) hover:text-(--schemes-blue-900) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-(--schemes-blue-100)",
          props.className,
        )}
      >
        <Pencil size={16} strokeWidth={2} className="shrink-0" />
        <Trans comment="Link button to report a scheme correction">Suggest a correction</Trans>
      </Link>
    );
  }

  return (
    <Link
      href="/contribute"
      target="_blank"
      rel="noopener noreferrer"
      className={cn(
        "inline-flex min-h-11 w-fit items-center gap-2 rounded-lg border border-(--schemes-blue-100) bg-white px-3 py-2 text-sm font-semibold text-(--schemes-blue-600) no-underline transition-[background-color,border-color,color] hover:bg-(--schemes-blue-50) hover:text-(--schemes-blue-900) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-(--schemes-blue-100)",
        props.className,
      )}
    >
      <PlusCircle size={16} strokeWidth={2} className="shrink-0" />
      <Trans comment="Link button to contribute a new scheme">Contribute a new scheme</Trans>
    </Link>
  );
}
