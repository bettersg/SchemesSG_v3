import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import SchemeLogo from "./scheme-logo";

describe("SchemeLogo", () => {
  it("keeps the agency's initials behind a logo until it arrives, then removes them", async () => {
    render(<SchemeLogo agency="Singapore Red Cross" image="https://logos.example/red-cross.png" />);
    const logo = screen.getByRole("img", { name: "Singapore Red Cross image" });
    expect(screen.getByText("SR")).toBeInTheDocument();

    Object.defineProperties(logo, { complete: { value: true }, naturalWidth: { value: 300 } });
    fireEvent.load(logo);

    await waitFor(() => expect(screen.queryByText("SR")).not.toBeInTheDocument());
  });

  it("keeps one white tile for every logo and draws a white logo dark, so it shows", () => {
    const { container } = render(<SchemeLogo agency="A" image="https://logos.example/white.svg" onDark />);

    expect(container.firstElementChild).toHaveClass("bg-white");
    expect(screen.getByRole("img")).toHaveClass("brightness-0");
  });

  it("skips filler words in the initials", () => {
    render(<SchemeLogo agency="Ministry of Health (MOH)" />);

    expect(screen.getByText("MH")).toBeVisible();
  });

  it("shows the initials for good when the logo cannot load", () => {
    render(<SchemeLogo agency="Singapore Red Cross" image="https://logos.example/gone.png" />);

    fireEvent.error(screen.getByRole("img"));

    expect(screen.getByText("SR")).toBeVisible();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });
});
