import { cn } from "@/lib/utils";
import { cssTransition } from "@/lib/design-system/motion";

export const productPageShell =
  "h-full w-full overflow-y-auto bg-(--schemes-bg)";

export const productPageContent = "mx-auto w-full max-w-5xl px-4 py-8 sm:px-8";

export const productFormContent = "mx-auto w-full max-w-2xl px-4 py-8 sm:px-8";

export const productHeading =
  "text-2xl font-semibold text-(--schemes-blue-900) sm:text-3xl";

export const sectionHeading =
  "font-(family-name:--font-head) text-lg font-semibold leading-snug text-(--schemes-blue-900)";

export const productHeadingHero =
  "font-(family-name:--font-head) text-3xl font-semibold leading-[1.1] tracking-tight text-(--schemes-blue-900) sm:text-4xl";

export const productSubheading = "text-sm font-medium text-(--schemes-muted)";

export const productCard =
  "rounded-lg border border-(--schemes-border) bg-(--schemes-surface)";

export const productCardPadded = cn(productCard, "p-6");

export const productCardHeading =
  "mb-4 text-base font-semibold text-(--schemes-blue-900)";

export const productCardHeadingLg =
  "mb-4 text-lg font-semibold text-(--schemes-blue-900)";

const productButtonBase =
  "inline-flex items-center justify-center gap-2 rounded-lg text-sm font-semibold transition-[background-color,border-color,color,opacity] disabled:cursor-not-allowed disabled:opacity-45";

export const productBlueOutlineSurface =
  "border-(--schemes-blue-100) bg-white text-(--schemes-blue-600)";

// Primary action. Matches the /about landing CTA (amber fill, dark ink,
// darken-on-hover). Blue is reserved for structural/secondary use.
export const productButtonSolidAmber = cn(
  productButtonBase,
  "bg-(--schemes-amber-400) text-(--schemes-ink) hover:bg-(--schemes-amber-500)",
);

export const productButtonSolidBlue = cn(
  productButtonBase,
  "bg-(--schemes-blue-600) text-white hover:bg-(--schemes-blue-800)",
);

export const productButtonOutlineBlue = cn(
  productButtonBase,
  "border",
  productBlueOutlineSurface,
  "hover:bg-(--schemes-blue-50) hover:text-(--schemes-blue-900)",
);

export const productButtonOutlineNeutral = cn(
  productButtonBase,
  "border border-(--schemes-border-neutral) bg-white text-(--schemes-ink-soft) hover:bg-(--schemes-blue-50) hover:text-(--schemes-blue-900)",
);

// Quiet toolbar control: thin neutral border, transparent fill, muted ink,
// subtle blue-tint on hover. For utility actions (filter, new chat) that should
// recede beneath the content, not compete as filled pills.
export const productButtonGhost = cn(
  productButtonBase,
  "border border-(--schemes-border-neutral) bg-transparent text-(--schemes-muted) hover:border-(--schemes-blue-100) hover:bg-(--schemes-blue-50) hover:text-(--schemes-blue-600)",
);

export const productButtonCompact = "h-11 min-h-11 px-3 py-2 text-xs";
export const productButtonDefault = "min-h-11 px-4 py-2.5";
export const productButtonProminent = "min-h-12 px-6 py-3";

export const productSegmentedList =
  "rounded-xl border border-(--schemes-border) bg-(--schemes-blue-50)";

export const productSegmentedTab =
  "relative z-10 rounded-lg text-sm font-semibold !text-(--schemes-blue-900)";

export const productSegmentedIndicator = "rounded-lg bg-white shadow-sm";

export const productInputText =
  "text-(--schemes-ink) placeholder:text-(--schemes-muted)";

export const productFormLabel =
  "text-xs font-semibold text-(--schemes-blue-900)";

export const productInputSurface =
  "rounded-lg border border-(--schemes-blue-100) bg-white text-(--schemes-ink) shadow-none transition-[background-color,border-color,box-shadow] placeholder:text-(--schemes-muted) focus-visible:border-(--schemes-blue-400) focus-visible:ring-2 focus-visible:ring-(--schemes-blue-100)";

export const productComposerSurface =
  "relative border bg-white transition-[border-color,box-shadow]";

export const productComposerLandingSurface = cn(
  "border-neutral-300 px-4 shadow-[0_4px_24px_rgba(0,0,0,0.08)] hover:shadow-[0_6px_32px_rgba(0,0,0,0.12)] focus-within:border-amber-400 focus-within:ring-2 focus-within:ring-amber-400/50",
  cssTransition.chromeState,
);

export const productComposerChatSurface =
  "border-(--schemes-border) px-3 shadow-[0_2px_12px_rgba(15,23,42,0.06)] focus-within:border-(--schemes-blue-100) focus-within:shadow-[0_4px_18px_rgba(15,23,42,0.10)]";

export const productComposerSingleLine = "flex items-center rounded-3xl";

export const productComposerMultiline = "flex flex-col rounded-3xl";

export const productComposerTextarea =
  "thin-scrollbar resize-none overscroll-contain bg-transparent text-(--schemes-ink) placeholder:text-(--schemes-muted)";

export const productComposerTextareaSingleLine = "flex-1";

export const productComposerTextareaMultiline = "w-full shrink-0 pr-8";

export const productComposerExpandButton =
  "absolute z-10 flex size-8 items-center justify-center rounded-full transition-colors";

export const productComposerSendButton = cn(
  "flex shrink-0 items-center justify-center rounded-full bg-amber-400 text-neutral-900 shadow-sm hover:bg-amber-500 disabled:cursor-not-allowed disabled:opacity-45",
  cssTransition.colorsState,
);

export const productFormInfoMessage =
  "rounded-lg border border-(--schemes-status-info-border) bg-(--schemes-status-info-bg) p-4 text-sm font-medium text-(--schemes-status-info-text)";

export const productFormAlertMessage =
  "rounded-lg border border-(--schemes-status-alert-border) bg-(--schemes-status-alert-bg) p-4 text-sm font-medium text-(--schemes-status-alert-text)";
