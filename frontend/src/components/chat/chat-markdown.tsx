"use client";

import { useLingui } from "@lingui/react/macro";
import { gfmTableFromMarkdown } from "mdast-util-gfm-table";
import { gfmTable } from "micromark-extension-gfm-table";
import type { ReactNode } from "react";
import ReactMarkdown, { type Options } from "react-markdown";

// Tables only. remark-gfm also links bare web addresses, and in Chinese text
// the link swallows the words after the address.
const remarkPlugins: Options["remarkPlugins"] = [
  function () {
    Object.assign(this.data(), {
      micromarkExtensions: [gfmTable()],
      fromMarkdownExtensions: [gfmTableFromMarkdown()],
    });
  },
];

function ScrollableTable({ children }: { children?: ReactNode }) {
  const { t } = useLingui();
  return (
    <div
      role="region"
      aria-label={t({ message: "Table", comment: "Screen reader name for a table of schemes in a chat answer" })}
      tabIndex={0}
      className="thin-scrollbar my-3 overflow-x-auto rounded-md border border-(--schemes-border) focus-visible:outline-2 focus-visible:outline-(--schemes-blue-600)"
    >
      <table>{children}</table>
    </div>
  );
}

export function ChatMarkdown({ text }: { text: string }) {
  return (
    <div className="markdown-content prose prose-sm max-w-none text-(--schemes-ink-soft)">
      <ReactMarkdown
        remarkPlugins={remarkPlugins}
        components={{ table: ScrollableTable }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
