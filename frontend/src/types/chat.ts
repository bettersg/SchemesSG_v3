export type UserMessage = {
  type: "user";
  text: string;
  /** The scheme whose page it was sent from, so "similar to this" means something. */
  scheme?: { id: string; name: string };
};

export type StatusStep = {
  id: string;
  label: string;
  message: string;
  phase?: string;
  /** Stable step id from the backend tool, for translated wording. */
  code?: string;
  params?: Record<string, string | number>;
};

export type BotMessage = {
  type: "bot";
  text: string;
  schemeUpdateCount?: number;
  /** The answer gives a phone number; ask the user to check it (#514). */
  checkNumbers?: boolean;
  statusSteps?: StatusStep[];
  rating?: "up" | "down";
};

export type Message = UserMessage | BotMessage;

export type QuickReplySuggestion = {
  label: string;
  value: string;
};
