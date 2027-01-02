"use client";
import { Message } from "@/providers";
import { useEffect, useRef, useState } from "react";
import Image from "next/image";
import Link from "next/link";
import { ChatMarkdown } from "@/components/chat/chat-markdown";
import { ChatScrollAnchor } from "@/components/chat/chat-scroll-anchor";
import { MessageEntrance } from "@/components/chat/message-entrance";
import { StreamingAssistantMessage } from "@/components/chat/streaming-assistant-message";
import { StreamStatusSteps } from "@/components/chat/stream-status-steps";
import { SchemeUpdateNotice } from "@/components/chat/scheme-update-notice";
import { StatusStepsAccordion } from "@/components/chat/status-steps-accordion";
import { StatusStep } from "@/providers/chat-provider";
import type { Rating, RatingSave } from "@/hooks/use-message-ratings";
import { givesCrisisNumber, givesOneEmergencyNumber } from "@/lib/emergency-numbers";
import FeedbackPrompt from "@/components/feedback/feedback-prompt";
import { PressEvent, ScrollShadow } from "@heroui/react";
import { useReducedMotion } from "framer-motion";
import { Trans, useLingui } from "@lingui/react/macro";

const SchemesSGAvatar = () => {
  const { t } = useLingui();
  return (
    <div className="flex h-7 w-7 items-center justify-center">
      <Image
        src="/logo.svg"
        alt={t`Schemes.sg logo`}
        width={24}
        height={24}
        className="h-6 w-6"
      />
    </div>
  );
};

const phoneLink =
  "font-semibold text-(--schemes-blue-600) underline underline-offset-2 hover:no-underline";

interface ChatMessageListProps {
  messages: Message[];
  streamingBlocks: string[];
  statusSteps?: StatusStep[];
  isGenerating?: boolean;
  onThumb?: (index: number, thumb: Rating) => void;
  ratingSave?: (index: number) => RatingSave | undefined;
  onNoticePress?: (e: PressEvent) => void;
}

export default function ChatMessageList({
  messages,
  streamingBlocks,
  statusSteps = [],
  isGenerating,
  onThumb,
  ratingSave,
  onNoticePress,
}: ChatMessageListProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const isUserPinnedToBottomRef = useRef(true);
  const lastScrollTopRef = useRef(0);
  const hasScrolledRef = useRef(false);
  const reduceMotion = useReducedMotion();
  const [showJumpToLatest, setShowJumpToLatest] = useState(false);
  // Which reply's "How I found these" is open, by its first step's id. The
  // streaming reply and the message it commits to are different elements, so
  // the open state lives here to survive the swap.
  const [openStepsId, setOpenStepsId] = useState<string | null>(null);
  const renderSteps = (steps: StatusStep[]) => (
    <StatusStepsAccordion
      steps={steps}
      expanded={steps[0]?.id === openStepsId}
      onExpandedChange={(open) => setOpenStepsId(open ? steps[0].id : null)}
    />
  );

  const isNearBottom = () => {
    const el = scrollRef.current;
    if (!el) return true;
    return el.scrollHeight - el.scrollTop - el.clientHeight < 96;
  };

  const handleScrollToBottom = (behavior: ScrollBehavior = "smooth") => {
    if (scrollRef.current) {
      scrollRef.current.scrollTo({
        top: scrollRef.current.scrollHeight,
        behavior: behavior,
      });
    }
    isUserPinnedToBottomRef.current = true;
    setShowJumpToLatest(false);
  };

  const handleScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    // Only scrolling up unpins. A smooth scroll down to the latest passes
    // through positions far from the bottom, and reading those as the user
    // leaving flashed the jump-to-latest button mid-glide.
    const scrolledUp = el.scrollTop < lastScrollTopRef.current;
    lastScrollTopRef.current = el.scrollTop;
    if (isNearBottom()) {
      isUserPinnedToBottomRef.current = true;
      setShowJumpToLatest(false);
    } else if (scrolledUp) {
      isUserPinnedToBottomRef.current = false;
      setShowJumpToLatest(true);
    }
  };

  useEffect(() => {
    if (!isUserPinnedToBottomRef.current) return;
    // Instant while streaming, so each chunk stays in view, and on first
    // paint, so restored history doesn't animate. Smooth once a reply
    // finishes: its notice, actions, and follow-up chips arrive together, and
    // snapping to them jumped the text up in one frame.
    const glide = !isGenerating && hasScrolledRef.current && !reduceMotion;
    hasScrolledRef.current = true;
    handleScrollToBottom(glide ? "smooth" : "instant");
  }, [messages, streamingBlocks, statusSteps, isGenerating, reduceMotion]);

  const nonEmptyStreamingBlocks = streamingBlocks.filter(
    (block) => block.trim().length > 0,
  );
  const displayedStreamingBlocks = nonEmptyStreamingBlocks.length
    ? nonEmptyStreamingBlocks
    : [""];
  const latestBotMessageIndex = messages.findLastIndex(
    (message) => message.type === "bot",
  );
  // Someone in danger or distress shouldn't be asked to rate the help they were given.
  const hasCrisisAnswer = messages.some(
    (message) => message.type === "bot" && givesCrisisNumber(message.text),
  );

  return (
    <ScrollShadow
      ref={scrollRef}
      onScroll={handleScroll}
      className="thin-scrollbar flex flex-1 flex-col gap-3 overflow-y-auto px-4 py-4 sm:px-5"
    >
      {messages.map((msg, i) => (
        <MessageEntrance
          key={i}
          // A bot message already faded in while it streamed; replaying the
          // entrance when it commits flashes text the user is reading.
          appear={msg.type === "user"}
          className={`flex items-end gap-2.5 ${msg.type === "user" ? "flex-row-reverse" : "flex-row"}`}
        >
          {/* {msg.type === "bot" && <SchemesSGAvatar />} */}
          {/* {msg.type === "user" && (
            <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-(--schemes-blue-600) text-[10px] font-semibold text-white">
              U
            </div>
          )} */}
          {msg.type === "bot" ? (
            <div className="group/message flex w-full max-w-full flex-col items-start gap-2">
              {i === latestBotMessageIndex && msg.statusSteps?.length
                ? renderSteps(msg.statusSteps)
                : null}
              <div className="w-full break-words text-sm leading-relaxed text-(--schemes-ink-soft)">
                <ChatMarkdown text={msg.text} />
              </div>
              {msg.checkNumbers ? (
                <p className="text-xs leading-relaxed text-(--schemes-muted)">
                  <Trans comment="Note under a chat answer that gives a phone number">
                    Check phone numbers on the official website before calling.
                  </Trans>
                </p>
              ) : null}
              {givesOneEmergencyNumber(msg.text) ? (
                <p className="text-sm leading-relaxed text-(--schemes-ink-soft)">
                  <Trans>
                    In immediate danger, call <a href="tel:999" className={phoneLink}>999</a> for the police or{" "}
                    <a href="tel:995" className={phoneLink}>995</a> for an ambulance or fire.
                  </Trans>
                </p>
              ) : null}
              {i === latestBotMessageIndex && msg.schemeUpdateCount ? (
                <SchemeUpdateNotice
                  count={msg.schemeUpdateCount}
                  onNoticePress={onNoticePress}
                />
              ) : null}
              {/* Every message in `messages` is already complete — the
                  in-flight response streams separately (StreamingAssistantMessage
                  below) and isn't in this list. So actions always show; gating
                  on isGenerating wrongly hid the previous message's actions while
                  a new query was answering. */}
              <MessageEntrance>
                <FeedbackPrompt
                  variant="rating"
                  text={msg.text}
                  rating={msg.rating}
                  ask={i === latestBotMessageIndex && !hasCrisisAnswer}
                  save={ratingSave?.(i)}
                  onThumb={(thumb) => onThumb?.(i, thumb)}
                />
              </MessageEntrance>
            </div>
          ) : (
            <div className="max-w-[min(90%,450px)] wrap-break-words rounded-2xl rounded-br-md bg-(--schemes-blue-50) px-3.5 py-2.5 text-sm leading-relaxed text-(--schemes-ink)">
              {msg.scheme ? (
                <Link
                  href={`/schemes/${msg.scheme.id}`}
                  lang="en"
                  className="block pb-1.5 text-xs font-semibold text-(--schemes-blue-600) underline underline-offset-2 hover:no-underline"
                >
                  {msg.scheme.name}
                </Link>
              ) : null}
              <p>{msg.text}</p>
            </div>
          )}
        </MessageEntrance>
      ))}

      {/* Status steps, then streaming message. Full width to match a finished
          bot message — a narrower cap here would wrap the text mid-stream and
          then visibly reflow wider once the message is finalized.

          Gated on isGenerating alone: it is set synchronously before the
          request's first await, while the first status event only arrives once
          the agent decides to call a tool. Also requiring a chunk or a step
          held the indicator hostage to the network.

          Once text arrives the live row becomes the collapsed "How I found
          these" accordion the committed message shows in the same slot, so
          finishing the stream inserts nothing above the text. */}
      {isGenerating && (
        <div className="flex items-end gap-2.5">
          <div className="flex w-full max-w-full flex-col items-start gap-2">
            {nonEmptyStreamingBlocks.length > 0 ? (
              renderSteps(statusSteps)
            ) : (
              <StreamStatusSteps steps={statusSteps} isActive={isGenerating} />
            )}
            {displayedStreamingBlocks.map((block, index) => (
              <StreamingAssistantMessage key={index} text={block} />
            ))}
          </div>
        </div>
      )}
      <ChatScrollAnchor
        show={showJumpToLatest}
        onClick={() => handleScrollToBottom()}
      />
    </ScrollShadow>
  );
}
