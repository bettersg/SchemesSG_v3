"use client";
import { useChat } from "@/providers";
import type { BotMessage, QuickReplySuggestion, StatusStep, UserMessage } from "@/providers";
import { RawSchemeData, Scheme } from "@/types/types";
import { useCallback, useEffect, useRef, useState } from "react";
import SchemesList from "@/components/chat/schemes-list";
import ChatMessageList from "@/components/chat/chat-message-list";
import ChatInputBar from "@/components/chat/chat-input-bar";
import { Tabs } from "@heroui/react";
import NewChatModal from "@/components/chat/new-chat-modal";
import { mapToScheme } from "@/lib/scheme-mappers";
import { ChatStreamEvent, streamChat } from "@/lib/schemes";
import { fetchWithAuth } from "@/lib/api";
import { track } from "@/lib/analytics";
import { Trans, useLingui } from "@lingui/react/macro";

// Module scope so the React Compiler purity lint does not flag Date.now(): it
// cannot tell a handler declared in the component body from render code.
const markNow = () => Date.now();
const msSince = (start: number) => Date.now() - start;
import {
  productSegmentedIndicator,
  productSegmentedList,
  productSegmentedTab,
} from "@/lib/design-system/product-styles";
import { timeout as motionTimeout } from "@/lib/design-system/motion";
import { FollowUpSuggestions } from "@/components/chat/follow-up-suggestions";
import { SchemesPanelPulse } from "@/components/chat/schemes-panel-pulse";
import { StreamingErrorCard } from "@/components/chat/streaming-error-card";
import NewChatButton from "./new-chat-button";

type ChatPageProps = {
  // Clears ChatHome's "chat started" latch so "New Chat" returns to the
  // landing screen instead of leaving an empty chat view mounted.
  onReset: () => void;
};

export default function ChatPage({ onReset }: ChatPageProps) {
  const { t } = useLingui();
  const {
    messages,
    setMessages,
    sessionId,
    schemes,
    setSchemes,
    setSessionId,
    quickReplies,
    setQuickReplies,
    showQuickReplies,
    setShowQuickReplies,
    draftMessage,
    setDraftMessage,
    draftScheme,
    setDraftScheme,
    resetModalIsOpen,
    setResetModalIsOpen,
    consumeIsResumedTurn,
    markTurnInterrupted,
  } = useChat();

  const [isGenerating, setIsGenerating] = useState(
    messages[messages.length - 1]?.type == "user",
  );
  const [statusSteps, setStatusSteps] = useState<StatusStep[]>([]);
  const statusStepsRef = useRef<StatusStep[]>([]);
  const [streamError, setStreamError] = useState<{
    message: string;
    answerStarted: boolean;
  } | null>(null);
  // Refs, not state: read inside stream callbacks, must not re-render.
  const sendAtRef = useRef<number | null>(null);
  const firstResultsAtRef = useRef<number | null>(null);
  const firstTokenAtRef = useRef<number | null>(null);
  const turnIndexRef = useRef(0);
  const lastMilestoneRef = useRef<"sent" | "status" | "token" | "results">(
    "sent",
  );
  const [streamingBlocks, setStreamingBlocks] = useState<string[]>([]);
  const streamingBlocksRef = useRef<string[]>([]);
  // Mobile-only Tabs selection (desktop shows chat + schemes side by side).
  const [selectedTab, setSelectedTab] = useState<"chat" | "schemes">("chat");

  // tracks number of schemes found when schemes list updates
  const schemesFoundCountRef = useRef(0);
  // the server flagged a phone number in this answer (#514)
  const checkNumbersRef = useRef(false);

  // guard against stale requests
  const activeRequestIdRef = useRef(0);
  // Aborts the turn in flight. Null when none is.
  const abortControllerRef = useRef<AbortController | null>(null);

  // snapshots chat state before sending request
  const schemesBeforeActiveRequestRef = useRef<Scheme[]>([]);
  const quickRepliesBeforeActiveRequestRef = useRef<QuickReplySuggestion[]>([]);
  const showQuickRepliesBeforeActiveRequestRef = useRef(false);
  const lastUserMessageRef = useRef("");
  const lastSchemeRef = useRef<UserMessage["scheme"]>(undefined);
  const hasVisibleQuickReplies =
    showQuickReplies && !isGenerating && quickReplies.length > 0;
  const schemesListIsLoading = isGenerating && schemes.length === 0;

  // Resume the last turn on mount when it has no answer yet. Covers both the
  // initial query from the hero and a refresh/interruption mid-stream: the user
  // message is persisted but the bot reply only commits on stream end, so a
  // reload would otherwise strand the user with a question and no response.
  useEffect(() => {
    // Already sent: React's strict mode runs this twice in development.
    if (abortControllerRef.current) return;
    const lastMessage = messages[messages.length - 1];
    if (lastMessage?.type === "user") {
      // Only a turn asked before counts as auto_resume; a hero handoff reaches
      // this same effect without having been sent.
      const turnIndex = messages.filter((m) => m.type === "user").length;
      const isResumed = consumeIsResumedTurn(
        `${turnIndex}:${lastMessage.text}`,
      );
      fetchResponse(lastMessage.text, sessionId || undefined, {
        turnIndex,
        sendTrigger: isResumed ? "auto_resume" : "user_submit",
      }, lastMessage.scheme);
    }
  }, []);

  const handleSend = async (input: string, scheme = draftScheme) => {
    const trimmed = input.trim();
    if (!trimmed || isGenerating) return;
    setMessages((prev) => [...prev, { type: "user", text: trimmed, scheme }]);
    setDraftMessage("");
    setShowQuickReplies(false);
    // `messages` is the pre-setMessages snapshot, so this turn isn't counted yet.
    await fetchResponse(trimmed, sessionId, {
      turnIndex: messages.filter((m) => m.type === "user").length + 1,
      sendTrigger: "user_submit",
    }, scheme);
  };

  const handleStopGenerating = () => {
    // Separate from a failure: both run the same rollback, but one is a user
    // decision and the other is a bug.
    if (sendAtRef.current !== null) {
      track("chat_turn_aborted", {
        ms_since_send: msSince(sendAtRef.current),
        had_streamed_text: streamingBlocksRef.current.length > 0,
      });
      sendAtRef.current = null;
    }
    abortControllerRef.current?.abort();
    rollbackActiveRequest();
  };

  // Toggle a thumbs rating on a bot message. Clicking the active rating clears
  // it (undo). State persists in sessionStorage for instant UI; we also POST
  // the rating to the backend (best-effort) so it's recorded server-side.
  const handleMsgRate = (index: number, rating: "up" | "down") => {
    const current = messages[index];
    const nextRating =
      current?.type === "bot" && current.rating === rating ? null : rating;

    setMessages((prev) =>
      prev.map((message, i) => {
        if (i !== index || message.type !== "bot") return message;
        return { ...message, rating: nextRating ?? undefined };
      }),
    );

    if (!sessionId) return;
    void fetchWithAuth(`${process.env.NEXT_PUBLIC_API_BASE_URL}/feedback`, {
      method: "POST",
      body: JSON.stringify({
        source: "chat",
        sessionId,
        messageIndex: index,
        rating: nextRating, // null = undo
      }),
    }).catch(() => {
      // Best-effort: the rating already shows locally; ignore network failures.
    });
  };

  const fetchResponse = async (
    userMessage: string,
    sessionId?: string,
    analytics?: {
      turnIndex: number;
      sendTrigger: "user_submit" | "auto_resume";
    },
    scheme?: UserMessage["scheme"],
  ) => {
    if (analytics) {
      sendAtRef.current = markNow();
      firstResultsAtRef.current = null;
      firstTokenAtRef.current = null;
      lastMilestoneRef.current = "sent";
      turnIndexRef.current = analytics.turnIndex;
      track("chat_message_send", {
        turn_index: analytics.turnIndex,
        send_trigger: analytics.sendTrigger,
      });
    }
    // snapshots chat state
    abortControllerRef.current?.abort();
    const controller = new AbortController();
    abortControllerRef.current = controller;
    const requestId = activeRequestIdRef.current + 1;
    activeRequestIdRef.current = requestId;
    // Claim the in-flight slot before the first await, not on the stream's
    // onStart: response headers can be seconds away on a slow connection, and
    // handleSend's guard is useless while it still reads false.
    setIsGenerating(true);
    schemesBeforeActiveRequestRef.current = schemes;
    quickRepliesBeforeActiveRequestRef.current = quickReplies;
    showQuickRepliesBeforeActiveRequestRef.current = showQuickReplies;
    lastUserMessageRef.current = userMessage;
    lastSchemeRef.current = scheme;
    resetStreamUi();
    setDraftMessage("");
    setDraftScheme(undefined);
    setQuickReplies([]);
    setShowQuickReplies(false);

    await streamChat(
      userMessage,
      {
        onEvent: (event) => handleStreamEvent(event, requestId),
        onError: (err) => {
          console.error(err);
          if (activeRequestIdRef.current === requestId) {
            handleStreamError();
          }
        },
        onEnd: () => {
          if (activeRequestIdRef.current === requestId) {
            handleStreamEnd();
          }
        },
      },
      sessionId,
      controller.signal,
      scheme?.id,
    );
  };

  const resetStreamUi = useCallback(() => {
    streamingBlocksRef.current = [];
    schemesFoundCountRef.current = 0;
    checkNumbersRef.current = false;
    statusStepsRef.current = [];
    setStreamingBlocks([]);
    setStatusSteps([]);
    setPendingSchemesTabPulse(false);
    setStreamError(null);
  }, []);

  const handleStreamEvent = (event: ChatStreamEvent, requestId: number) => {
    if (activeRequestIdRef.current !== requestId) return;

    switch (event.type) {
      case "action_message": {
        const data = (event.data ?? {}) as {
          phase?: string;
          label?: string;
          message?: string;
          code?: string;
          params?: Record<string, string | number>;
        };
        if (lastMilestoneRef.current === "sent") {
          lastMilestoneRef.current = "status";
        }
        appendStatusStep(
          "action_message",
          data.label,
          data.message,
          requestId,
          {
            code: data.code,
            params: data.params,
          },
        );
        break;
      }
      case "text": {
        const data = (event.data ?? {}) as {
          chunk?: string;
          content?: string;
          text?: string;
          blockIndex?: number;
          block_index?: number;
          messageIndex?: number;
          message_index?: number;
        };
        // First visible token: the latency that decides whether they wait.
        if (firstTokenAtRef.current === null) {
          firstTokenAtRef.current = markNow();
          lastMilestoneRef.current = "token";
        }
        appendStreamingChunk(
          data.chunk ?? data.content ?? data.text ?? "",
          data.blockIndex ??
            data.block_index ??
            data.messageIndex ??
            data.message_index,
        );
        break;
      }
      case "status": {
        const data = (event.data ?? {}) as {
          label?: string;
          phase?: string;
          sessionID?: string;
          sessionId?: string;
        };
        if (data.phase === "session_started") {
          const nextSessionId = data.sessionID ?? data.sessionId;
          if (nextSessionId) setSessionId(nextSessionId);
        }
        break;
      }
      case "schemes_update": {
        lastMilestoneRef.current = "results";
        const data = (event.data ?? {}) as { schemes?: RawSchemeData[] };
        const rawSchemes = data.schemes;
        if (rawSchemes) {
          const parsedSchemes: Scheme[] = rawSchemes.map((scheme) =>
            mapToScheme(scheme as RawSchemeData),
          );
          setSchemes(parsedSchemes);
          schemesFoundCountRef.current = parsedSchemes.length;
          if (parsedSchemes.length > 0 && firstResultsAtRef.current === null) {
            firstResultsAtRef.current = markNow();
          }
          setPendingSchemesTabPulse(parsedSchemes.length > 0);
        }
        break;
      }
      case "check_numbers": {
        checkNumbersRef.current = true;
        break;
      }
      case "followups": {
        const data = (event.data ?? {}) as {
          items?: Record<string, string>;
        };
        const items = data.items ?? {};
        const replies = Object.entries(items).map(([key, value]) => ({
          label: key,
          value: String(value),
        }));
        setQuickReplies(replies);
        break;
      }
      case "error": {
        const data = (event.data ?? {}) as { reason?: string };
        if (data.reason === "timeout") {
          handleStreamError(
            t({
              message:
                "That took too long. Try again, or ask a simpler question.",
              comment:
                "Chat error after the answer timed out, above a Try again button",
            }),
          );
        } else {
          handleStreamError();
        }
        break;
      }
      case "done": {
        abortControllerRef.current = null;
        if (sendAtRef.current !== null) {
          const doneAt = markNow();
          track("chat_answer_shown", {
            turn_index: turnIndexRef.current,
            schemes_found: schemesFoundCountRef.current,
            // 0 when the stream finished without any useful result cards.
            ms_to_first_results: firstResultsAtRef.current
              ? firstResultsAtRef.current - sendAtRef.current
              : 0,
            // 0 when the stream finished without ever emitting text.
            ms_to_first_token: firstTokenAtRef.current
              ? firstTokenAtRef.current - sendAtRef.current
              : 0,
            ms_to_done: doneAt - sendAtRef.current,
          });
          sendAtRef.current = null;
        }
        commitStreamingBlocks(true);
        setStatusSteps([]);
        setIsGenerating(false);
        setShowQuickReplies(true);
        break;
      }
    }
  };

  const appendStatusStep = (
    phase: string | undefined,
    label: string | undefined,
    message: string | undefined,
    requestId: number,
    copy?: Pick<StatusStep, "code" | "params">,
  ) => {
    if (!label || !message) return;
    if (streamingBlocksRef.current.some(Boolean)) return;

    const step: Omit<StatusStep, "id"> = {
      label,
      message,
      phase,
      code: copy?.code,
      params: copy?.params,
    };
    setStatusSteps((prev) => {
      if (prev.at(-1)?.label === step.label) {
        statusStepsRef.current = prev;
        return prev;
      }
      // By place and not by time, because two steps can arrive in the same millisecond.
      const next = [...prev, { ...step, id: `${requestId}-${prev.length}` }];
      statusStepsRef.current = next;
      return next;
    });
  };

  const appendStreamingChunk = (chunk: string, blockIndex?: number) => {
    if (!chunk) return;

    const blocks = [...streamingBlocksRef.current];
    const targetIndex =
      typeof blockIndex === "number" && blockIndex >= 0
        ? blockIndex
        : Math.max(blocks.length - 1, 0);

    while (blocks.length <= targetIndex) {
      blocks.push("");
    }

    blocks[targetIndex] = `${blocks[targetIndex] ?? ""}${chunk}`;
    streamingBlocksRef.current = blocks;
    setStreamingBlocks(blocks);
  };

  const commitStreamingBlocks = useCallback(
    (includeSchemeUpdate = false) => {
      const blocks = streamingBlocksRef.current
        .map((block) => block.trim())
        .filter(Boolean);

      if (blocks.length > 0) {
        const schemeUpdateCount = includeSchemeUpdate
          ? schemesFoundCountRef.current
          : 0;
        const completedStatusSteps = includeSchemeUpdate
          ? statusStepsRef.current
          : [];
        const checkNumbers = includeSchemeUpdate && checkNumbersRef.current;
        const newBotMessages = blocks.map((text, index) => ({
          type: "bot" as const,
          text,
          ...(schemeUpdateCount > 0 && index === blocks.length - 1
            ? { schemeUpdateCount }
            : {}),
          ...(completedStatusSteps.length > 0 && index === blocks.length - 1
            ? { statusSteps: completedStatusSteps }
            : {}),
          ...(checkNumbers && index === blocks.length - 1
            ? { checkNumbers }
            : {}),
        })) as BotMessage[];
        setMessages((prev) => [...prev, ...newBotMessages]);
      }

      if (includeSchemeUpdate) {
        schemesFoundCountRef.current = 0;
        checkNumbersRef.current = false;
        statusStepsRef.current = [];
      }
      streamingBlocksRef.current = [];
      setStreamingBlocks([]);
    },
    [setMessages],
  );

  const handleStreamError = (
    message = t`The connection dropped before the response finished. Send it again when ready.`,
  ) => {
    const hadText = streamingBlocksRef.current.length > 0;
    if (sendAtRef.current !== null) {
      track("chat_turn_failed", {
        // Never the error text, only the coarse stage: failing before any
        // token means the request fell over, after means the stream broke.
        failure_stage: hadText ? "stream" : "request",
        ms_since_send: msSince(sendAtRef.current),
        had_streamed_text: hadText,
      });
      sendAtRef.current = null;
    }
    rollbackActiveRequest(message, hadText);
  };

  const handleStreamEnd = () => {
    commitStreamingBlocks(true);
    setStatusSteps([]);
    setIsGenerating(false);
  };

  // Abandonment is an absence: no done, no stop, no error. On visibilitychange
  // to hidden rather than pagehide, because logEvent has no beacon transport
  // and the network is still up at hidden. Overcounts a tab switch that
  // returns, so read it as an upper bound.
  const isMountedRef = useRef(false);
  useEffect(() => {
    isMountedRef.current = true;
    const onLeft = () => {
      if (sendAtRef.current === null) return;
      track("chat_turn_abandoned", {
        last_milestone: lastMilestoneRef.current,
        ms_since_send: Date.now() - sendAtRef.current,
      });
      sendAtRef.current = null;
    };
    const onHidden = () => {
      if (document.visibilityState === "hidden") onLeft();
    };

    document.addEventListener("visibilitychange", onHidden);
    return () => {
      document.removeEventListener("visibilitychange", onHidden);
      isMountedRef.current = false;
      // Going to another page ends the turn. Its question stays, and the effect
      // that sends an unanswered one asks it again on return. Left running, its
      // answer could land after the next question's, and the composer stayed off.
      queueMicrotask(() => {
        // Strict mode unmounts and mounts again at once, which is not leaving.
        if (isMountedRef.current || !abortControllerRef.current) return;
        abortControllerRef.current.abort();
        activeRequestIdRef.current += 1;
        markTurnInterrupted(`${turnIndexRef.current}:${lastUserMessageRef.current}`);
        onLeft();
      });
    };
  }, [markTurnInterrupted]);

  const rollbackActiveRequest = useCallback(
    (errorMessage?: string, answerStarted = false) => {
      activeRequestIdRef.current += 1;
      abortControllerRef.current = null;
      setDraftMessage(lastUserMessageRef.current);
      setDraftScheme(lastSchemeRef.current);
      setMessages((prev) => {
        const next = [...prev];
        let lastUserIndex = -1;
        for (let index = next.length - 1; index >= 0; index -= 1) {
          const message = next[index];
          if (
            message.type === "user" &&
            message.text === lastUserMessageRef.current
          ) {
            lastUserIndex = index;
            break;
          }
        }
        if (lastUserIndex >= 0) {
          next.splice(lastUserIndex, 1);
        }
        return next;
      });
      setSchemes(schemesBeforeActiveRequestRef.current);
      setQuickReplies(quickRepliesBeforeActiveRequestRef.current);
      setShowQuickReplies(showQuickRepliesBeforeActiveRequestRef.current);
      streamingBlocksRef.current = [];
      setStreamingBlocks([]);
      statusStepsRef.current = [];
      setStatusSteps([]);
      setIsGenerating(false);
      schemesFoundCountRef.current = 0;
      setPendingSchemesTabPulse(false);
      setStreamError(
        errorMessage ? { message: errorMessage, answerStarted } : null,
      );
    },
    [
      setMessages,
      setSchemes,
      setQuickReplies,
      setDraftMessage,
      setDraftScheme,
      setShowQuickReplies,
    ],
  );

  const handleReset = () => {
    [
      "schemes",
      "userMessages",
      "sessionID",
      "userQuery",
      "totalCount",
      "nextCursor",
      "quickReplies",
    ].forEach((k) => sessionStorage.removeItem(k));
    setSchemes([]);
    setMessages([]);
    setSessionId("");
    setResetModalIsOpen(false);
    onReset();
    // Supersede the in-flight request the abort below cancels, so its onEnd
    // can't pass the requestId guard and run handleStreamEnd after the reset.
    activeRequestIdRef.current += 1;
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    resetStreamUi();
    setQuickReplies([]);
    setDraftMessage("");
    setDraftScheme(undefined);
    setIsGenerating(false);
    setShowQuickReplies(false);
  };

  // pulse schemes tab in mobile view when schemes list updated
  const [pulseSchemesTab, setPulseSchemesTab] = useState(false);
  const [pendingSchemesTabPulse, setPendingSchemesTabPulse] = useState(false);
  // pulse schemes tab in mobile view if schemes list updated
  useEffect(() => {
    if (!pendingSchemesTabPulse || schemesListIsLoading) {
      return;
    }
    setPulseSchemesTab(true);
    setPendingSchemesTabPulse(false);
  }, [pendingSchemesTabPulse, schemesListIsLoading]);
  // clear pulsing schemes tab in mobile view after the notification window
  useEffect(() => {
    if (!pulseSchemesTab) return;
    const timeout = setTimeout(
      () => setPulseSchemesTab(false),
      motionTimeout.schemesTabPulseMs,
    );
    return () => clearTimeout(timeout);
  }, [pulseSchemesTab]);

  const handleNoticePress = () => {
    setSelectedTab("schemes");
  };

  return (
    <div className="w-full max-w-[1400px] h-full mx-auto flex flex-col bg-(--schemes-bg) overflow-hidden">
      <div className="hidden md:flex flex-1 overflow-hidden">
        {/* position:relative so the left drawer can anchor to this column. */}
        <div className="basis-1 flex-1 flex flex-col overflow-hidden relative min-w-0">
          {/* No onNoticePress: desktop shows the schemes list alongside, so
              the notice is a static badge, not a tab jump. */}
          <ChatMessageList
            messages={messages}
            streamingBlocks={streamingBlocks}
            statusSteps={statusSteps}
            isGenerating={isGenerating}
            onMsgRate={handleMsgRate}
          />

          {/* Quick replies */}
          {hasVisibleQuickReplies && (
            <FollowUpSuggestions
              suggestions={quickReplies}
              onSelect={(s) => {
                setDraftMessage(s);
                setDraftScheme(undefined);
              }}
            />
          )}

          {streamError && (
            <StreamingErrorCard
              message={streamError.message}
              answerStarted={streamError.answerStarted}
              onRetry={() => handleSend(lastUserMessageRef.current, lastSchemeRef.current)}
              onNewChat={() => setResetModalIsOpen(true)}
            />
          )}

          {/* Input */}
          <ChatInputBar
            onSend={handleSend}
            onStop={handleStopGenerating}
            isGenerating={isGenerating}
            value={draftMessage}
            onValueChange={setDraftMessage}
          />
        </div>

        <SchemesList
          handleNewChat={() => setResetModalIsOpen(true)}
          isGenerating={schemesListIsLoading}
        />
      </div>
      {/* Mobile:  Tabs layout */}
      <div className="relative md:hidden h-full">
        <Tabs
          className="w-full h-full flex flex-col gap-0!"
          selectedKey={selectedTab}
          onSelectionChange={(key) =>
            setSelectedTab(key === "schemes" ? "schemes" : "chat")
          }
        >
          <Tabs.ListContainer className="p-4 flex flex-wrap gap-2 items-center">
            <Tabs.List
              aria-label={t({
                message: "Options",
                comment:
                  "Aria label for the mobile tab list switching between chat and schemes views",
              })}
              className={`${productSegmentedList} w-auto grow`}
            >
              <Tabs.Tab id="chat" className={productSegmentedTab}>
                <Trans comment="Mobile tab label for the conversation view">
                  Chat
                </Trans>
                <Tabs.Indicator className={productSegmentedIndicator} />
              </Tabs.Tab>
              <Tabs.Tab id="schemes" className={productSegmentedTab}>
                <SchemesPanelPulse active={pulseSchemesTab}>
                  <Trans comment="Mobile tab label for the results list">
                    Schemes
                  </Trans>
                </SchemesPanelPulse>
                <Tabs.Indicator className={productSegmentedIndicator} />
              </Tabs.Tab>
            </Tabs.List>
            <NewChatButton onPress={() => setResetModalIsOpen(true)} />
          </Tabs.ListContainer>
          <Tabs.Panel className="flex-1 min-h-0 p-0!" id="chat">
            <div className="h-full basis-1 flex-1 flex flex-col overflow-hidden relative min-w-0">
              {/* Messages */}
              <ChatMessageList
                messages={messages}
                streamingBlocks={streamingBlocks}
                statusSteps={statusSteps}
                isGenerating={isGenerating}
                onMsgRate={handleMsgRate}
                onNoticePress={handleNoticePress}
              />

              {/* Quick replies */}
              {hasVisibleQuickReplies && (
                <FollowUpSuggestions
                  suggestions={quickReplies}
                  onSelect={(s) => {
                    setDraftMessage(s);
                    setDraftScheme(undefined);
                  }}
                />
              )}

              {streamError && (
                <StreamingErrorCard
                  message={streamError.message}
                  answerStarted={streamError.answerStarted}
                  onRetry={() => handleSend(lastUserMessageRef.current, lastSchemeRef.current)}
                  onNewChat={() => setResetModalIsOpen(true)}
                />
              )}

              {/* Input */}
              <ChatInputBar
                onSend={handleSend}
                onStop={handleStopGenerating}
                isGenerating={isGenerating}
                value={draftMessage}
                onValueChange={setDraftMessage}
              />
            </div>
          </Tabs.Panel>
          <Tabs.Panel className="flex-1 min-h-0 !p-0" id="schemes">
            <SchemesList
              handleNewChat={() => setResetModalIsOpen(true)}
              isGenerating={schemesListIsLoading}
            />
          </Tabs.Panel>
        </Tabs>
      </div>

      {/* Reset modal */}
      <NewChatModal
        isOpen={resetModalIsOpen}
        onOpenChange={setResetModalIsOpen}
        handleReset={handleReset}
      />
    </div>
  );
}
