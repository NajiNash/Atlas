import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Workspace } from "../src/components/workspace";

vi.mock("../src/components/connection-status", () => ({
  ConnectionStatus: () => null,
}));

let media: EventTarget & { matches: boolean };
beforeEach(() => {
  media = Object.assign(new EventTarget(), { matches: true });
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => media),
  );
});
afterEach(() => {
  cleanup();
  document.body.style.overflow = "";
  vi.unstubAllGlobals();
});

it("restores the previous overflow when the drawer is closed", () => {
  document.body.style.overflow = "auto";
  render(<Workspace />);
  fireEvent.click(
    screen.getByRole("button", { name: "Open workspace navigation" }),
  );
  expect(document.body.style.overflow).toBe("hidden");
  fireEvent.keyDown(document, { key: "Escape" });
  expect(document.body.style.overflow).toBe("auto");
});

it("closes on desktop and stays closed when returning to mobile", () => {
  document.body.style.overflow = "auto";
  render(<Workspace />);
  const toggle = screen.getByRole("button", {
    name: "Open workspace navigation",
  });
  fireEvent.click(toggle);
  act(() => {
    media.matches = false;
    media.dispatchEvent(new Event("change"));
  });
  expect(document.body.style.overflow).toBe("auto");
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  act(() => {
    media.matches = true;
    media.dispatchEvent(new Event("change"));
  });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(document.body.style.overflow).toBe("auto");
});

it("restores the previous overflow when an open drawer unmounts", () => {
  document.body.style.overflow = "scroll";
  const { unmount } = render(<Workspace />);
  fireEvent.click(
    screen.getByRole("button", { name: "Open workspace navigation" }),
  );
  expect(document.body.style.overflow).toBe("hidden");
  unmount();
  expect(document.body.style.overflow).toBe("scroll");
});
