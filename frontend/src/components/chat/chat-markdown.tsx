"use client";

import { useLingui } from "@lingui/react/macro";
import { gfmTableFromMarkdown } from "mdast-util-gfm-table";
import { gfmTable } from "micromark-extension-gfm-table";
import type { ReactNode } from "react";
import ReactMarkdown, { type Options } from "react-markdown";
import { OpensInNewTab } from "@/components/schemes/opens-in-new-tab";
import { keepPhoneLinks, linkContacts } from "@/lib/link-contacts";

// Tables only. remark-gfm also links bare web addresses, and in Chinese text
// the link swallows the words after the address. linkContacts does not.
const remarkPlugins: Options["remarkPlugins"] = [
  function () {
    Object.assign(this.data(), {
      micromarkExtensions: [gfmTable()],
      fromMarkdownExtensions: [gfmTableFromMarkdown()],
    });
  },
  linkContacts,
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

function AnswerLink({ href = "", children }: { href?: string; children?: ReactNode }) {
  const external = /^https?:/i.test(href);
  return (
    <a
      href={href}
      {...(external && { target: "_blank", rel: "noopener noreferrer" })}
      className="font-semibold text-(--schemes-blue-600) underline underline-offset-2 hover:no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-(--schemes-blue-600)"
    >
      {children}
      {external && <OpensInNewTab />}
    </a>
  );
}

export function ChatMarkdown({ text }: { text: string }) {
  return (
    <div className="markdown-content prose prose-sm max-w-none text-(--schemes-ink-soft)">
      <ReactMarkdown
        remarkPlugins={remarkPlugins}
        components={{ a: AnswerLink, table: ScrollableTable }}
        urlTransform={keepPhoneLinks}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
