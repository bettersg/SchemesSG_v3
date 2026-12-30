import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LanguageProvider } from "@/lib/landing-i18n";
import { ChatProvider, useChat } from "@/providers/chat-provider";
import { CHAT_STORAGE_KEYS } from "@/lib/chat-storage";
import { markWhatsNewSeen } from "@/lib/whats-new";
import { http, HttpResponse } from "msw";
import { TEST_API_URL } from "@/test/mocks/handlers";
import { server } from "@/test/mocks/server";
import { Navbar } from "./navbar";

const navigation = vi.hoisted(() => ({ pathname: "/catalog" }));

vi.mock("next/navigation", () => ({
  usePathname: () => navigation.pathname,
}));

afterEach(() => {
  navigation.pathname = "/catalog";
  sessionStorage.clear();
});

function ResetModalProbe() {
  const { hasActiveChat, resetModalIsOpen } = useChat();
  return <output data-active={hasActiveChat} data-confirm={resetModalIsOpen} />;
}

async function renderNavbar({
  pathname,
  activeChat,
}: {
  pathname: string;
  activeChat: boolean;
}) {
  navigation.pathname = pathname;
  if (activeChat) {
    sessionStorage.setItem(
      CHAT_STORAGE_KEYS.messages,
      JSON.stringify([{ type: "user", text: "help with rent" }]),
    );
  }
  const view = render(
    <LanguageProvider>
      <ChatProvider>
        <Navbar />
        <ResetModalProbe />
      </ChatProvider>
    </LanguageProvider>,
  );
  const probe = view.container.querySelector("output")!;
  // The provider restores the chat from sessionStorage after mount.
  await vi.waitFor(() => expect(probe.dataset.active).toBe(String(activeChat)));
  const logo = view.container.querySelector<HTMLAnchorElement>('a[href="/"]')!;
  return { probe, logo };
}

describe("Navbar", () => {
  it("marks the page you are on, with plain links rather than links inside tabs", async () => {
    const { probe } = await renderNavbar({ pathname: "/catalog/education", activeChat: false });
    const menu = within(probe.parentElement!.querySelector<HTMLElement>("header nav ul")!);

    expect(menu.getAllByRole("link").map((link) => [link.textContent, link.getAttribute("aria-current")])).toEqual([
      ["Catalogue", "page"],
      ["Search schemes", null],
      ["Contribute", null],
      ["About", null],
    ]);
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
  });

  it("marks only What's new as current on its own page", async () => {
    navigation.pathname = "/whats-new";

    render(
      <LanguageProvider>
        <ChatProvider>
          <Navbar />
        </ChatProvider>
      </LanguageProvider>,
    );

    expect(new Set(screen.getAllByRole("link").filter((link) => link.hasAttribute("aria-current")).map((link) => link.textContent))).toEqual(new Set(["What's new"]));
    expect(screen.getAllByRole("link", { name: "What's new" })[0]).toHaveAttribute("aria-current", "page");
  });

  it("marks What's new for a returning visitor with unseen changes", async () => {
    markWhatsNewSeen(Date.parse("2026-11-01T00:00:00Z"));
    server.use(
      http.get(`${TEST_API_URL}/whats_new`, () =>
        HttpResponse.json({
          updates: [],
          new_schemes: [{ scheme_id: "a", scheme: "A", created_at: "2026-11-20T00:00:00Z" }],
        }),
      ),
    );

    render(
      <LanguageProvider>
        <ChatProvider>
          <Navbar />
        </ChatProvider>
      </LanguageProvider>,
    );

    expect(
      await screen.findByRole("link", { name: "What's new (new since your last visit)" }),
    ).toHaveAttribute("href", "/whats-new");
    // Mobile keeps the link inside the menu, so the menu button carries the dot too.
    expect(
      within(screen.getByRole("button", { name: "Open menu" })).getByTestId("menu-unread-dot"),
    ).toBeInTheDocument();
  });

  it("opens and closes the mobile navigation with core routes available", async () => {
    const user = userEvent.setup();
    const { unmount } = render(
      <LanguageProvider>
        <ChatProvider>
          <Navbar />
        </ChatProvider>
      </LanguageProvider>,
    );

    await user.click(screen.getByRole("button", { name: "Open menu" }));
    expect(screen.getByRole("button", { name: "Close menu" })).toBeVisible();
    expect(
      screen.getAllByRole("link", { name: "Catalogue" }).length,
    ).toBeGreaterThan(1);
    expect(
      screen.getAllByRole("link", { name: "Contribute" }).length,
    ).toBeGreaterThan(1);
    expect(
      screen.getAllByRole("link", { name: "About" }).length,
    ).toBeGreaterThan(1);

    await user.click(screen.getByRole("button", { name: "Close menu" }));
    expect(screen.getByRole("button", { name: "Open menu" })).toBeVisible();
    expect(document.documentElement.dataset.mobileNavHidden).toBe("false");

    unmount();
    expect(document.documentElement.dataset.mobileNavHidden).toBeUndefined();
  });

  it("offers a reset from the logo during a chat on the search page", async () => {
    const { probe, logo } = await renderNavbar({
      pathname: "/",
      activeChat: true,
    });

    // fireEvent.click returns false when a handler cancels the navigation.
    expect(fireEvent.click(logo)).toBe(false);
    expect(probe.dataset.confirm).toBe("true");
  });

  it("offers a reset from the Search tab during a chat", async () => {
    const { probe } = await renderNavbar({ pathname: "/", activeChat: true });

    const searchTab = screen.getByRole("link", { name: /Search schemes/ });
    expect(fireEvent.click(searchTab)).toBe(false);
    expect(probe.dataset.confirm).toBe("true");
  });

  it("navigates straight to search when there is no chat", async () => {
    const { probe, logo } = await renderNavbar({
      pathname: "/",
      activeChat: false,
    });

    expect(fireEvent.click(logo)).toBe(true);
    expect(probe.dataset.confirm).toBe("false");
  });

  it("navigates straight to search from another page, chat or not", async () => {
    const { probe, logo } = await renderNavbar({
      pathname: "/catalog",
      activeChat: true,
    });

    expect(fireEvent.click(logo)).toBe(true);
    expect(probe.dataset.confirm).toBe("false");
  });
});
