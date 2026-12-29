import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ExternalLink } from "lucide-react";
import { useLingui } from "@lingui/react/macro";
import { OpensInNewTab } from "@/components/schemes/opens-in-new-tab";
import { cn, siteOf } from "@/lib/utils";

const EDGE = 8;
const GAP = 8;
/** Long enough to move from the number onto the card. */
const LEAVE_MS = 200;

/** Closes the card that is open, so there is only ever one. */
const openCard: { close?: () => void } = {};

/**
 * Where a fact comes from: a small number that opens a card with one link. A
 * mouse opens it by resting on the number, and a click, tap or Enter keeps it
 * open. On touch screens the card sits at the bottom, clear of the finger,
 * and covers the pinned bar there.
 */
export default function Citation({ number, href, title }: { number: string; href: string; title?: string }) {
  const { t } = useLingui();
  const [open, setOpen] = useState<false | "hover" | "kept">(false);
  const isOpen = open !== false;
  const rootRef = useRef<HTMLSpanElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const cardRef = useRef<HTMLSpanElement>(null);
  const leaving = useRef<ReturnType<typeof setTimeout>>(undefined);
  const site = siteOf(href);
  const name = title?.trim() || site;

  const close = useCallback(() => setOpen(false), []);
  const show = (how: "hover" | "kept") => {
    if (openCard.close !== close) openCard.close?.();
    openCard.close = close;
    setOpen(how);
  };
  useEffect(
    () => () => {
      clearTimeout(leaving.current);
      if (openCard.close === close) openCard.close = undefined;
    },
    [close],
  );

  useLayoutEffect(() => {
    if (!isOpen) return;
    const [card, button] = [cardRef.current!, buttonRef.current!];
    // The top layer: nothing on the page can cover it or cut it off.
    card.showPopover?.();
    // Focus scrolls a number into view after Enter opened it, so it can start outside.
    let wasInView = false;
    const place = () => {
      const at = button.getBoundingClientRect();
      const [width, height] = [document.documentElement.clientWidth, window.innerHeight];
      const inView = at.bottom >= 0 && at.top <= height;
      if (wasInView && !inView) return close();
      wasInView = inView;
      const x = at.left + at.width / 2 - card.offsetWidth / 2;
      const above = at.top - GAP - card.offsetHeight;
      card.style.setProperty("--x", `${Math.max(EDGE, Math.min(x, width - card.offsetWidth - EDGE))}px`);
      card.style.setProperty("--y", `${above >= EDGE ? above : at.bottom + GAP}px`);
    };
    place();
    window.addEventListener("scroll", place, { capture: true, passive: true });
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("scroll", place, { capture: true });
      window.removeEventListener("resize", place);
    };
  }, [isOpen, close]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) close();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // Focus somewhere else stays there: a mouse only passed over the number.
      if (open === "kept" || rootRef.current?.contains(document.activeElement)) buttonRef.current?.focus();
      close();
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open, close]);

  return (
    <span
      ref={rootRef}
      onPointerEnter={(event) => {
        if (event.pointerType !== "mouse") return;
        clearTimeout(leaving.current);
        if (!open) show("hover");
      }}
      onPointerLeave={(event) => {
        if (event.pointerType !== "mouse") return;
        leaving.current = setTimeout(() => setOpen((now) => (now === "hover" ? false : now)), LEAVE_MS);
      }}
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) close();
      }}
    >
      <button
        ref={buttonRef}
        type="button"
        aria-expanded={isOpen}
        aria-label={t({
          message: `Source ${number}: ${name}`,
          comment: "Read out for a small number after a fact on a scheme page. It opens a card that links to the web page the fact comes from. {number} is the number and {name} the title of that page",
        })}
        onClick={() => (open === "kept" ? close() : show("kept"))}
        className={cn(
          // The ::after is the area to press: larger than the number, short of the next one.
          "relative inline-flex h-5 min-w-5 cursor-pointer items-center justify-center rounded-full px-1 align-[0.15em] text-xs font-semibold leading-none tabular-nums transition-colors after:absolute after:-inset-x-0.5 after:-inset-y-2.5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--schemes-blue-600)",
          isOpen
            ? "bg-(--schemes-blue-600) text-white"
            : "bg-(--schemes-blue-50) text-(--schemes-blue-600) hover:bg-(--schemes-blue-100)",
        )}
      >
        {number}
      </button>
      {isOpen && (
        <span
          ref={cardRef}
          popover="manual"
          className="fixed inset-auto left-(--x) top-(--y) m-0 block w-max max-w-[min(20rem,calc(100vw-1rem))] overflow-visible whitespace-normal rounded-xl border border-(--schemes-border) bg-(--schemes-surface) p-0 shadow-[0_4px_18px_rgba(15,23,42,0.12)] motion-safe:transition-[opacity,translate] motion-safe:duration-150 motion-safe:starting:opacity-0 pointer-coarse:inset-x-0 pointer-coarse:bottom-0 pointer-coarse:top-auto pointer-coarse:mx-auto pointer-coarse:w-auto pointer-coarse:max-w-none pointer-coarse:rounded-b-none pointer-coarse:pb-[env(safe-area-inset-bottom)] pointer-coarse:sm:max-w-md pointer-coarse:motion-safe:starting:translate-y-3"
        >
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="group flex items-start gap-4 rounded-xl px-4 py-3 text-left text-base leading-snug pointer-coarse:px-5 pointer-coarse:py-5 focus-visible:outline-2 focus-visible:outline-(--schemes-blue-600)"
          >
            <span className="min-w-0 flex-1">
              <span className="font-semibold text-(--schemes-blue-600) underline underline-offset-4 group-hover:no-underline">
                {name}
              </span>{" "}
              {name !== site && (
                <span className="mt-1 block text-sm font-normal text-(--schemes-muted)">{site}</span>
              )}{" "}
              <OpensInNewTab />
            </span>
            <ExternalLink size={18} strokeWidth={2} className="mt-0.5 shrink-0 text-(--schemes-blue-600)" aria-hidden="true" />
          </a>
        </span>
      )}
    </span>
  );
}
