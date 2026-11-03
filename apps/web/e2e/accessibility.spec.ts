import { mockSession } from "./session-fixture";
import { expect, test } from "@playwright/test";
test.beforeEach(async ({ page }) => { await mockSession(page); });


function luminance(color: string) {
  const channels = color
    .match(/[\d.]+/g)
    ?.slice(0, 3)
    .map(Number);
  if (!channels || channels.length !== 3)
    throw new Error(`Unsupported color: ${color}`);
  const linear = channels.map((value) => {
    const channel = value / 255;
    return channel <= 0.04045
      ? channel / 12.92
      : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

function contrast(first: string, second: string) {
  const values = [luminance(first), luminance(second)].sort((a, b) => b - a);
  return (values[0] + 0.05) / (values[1] + 0.05);
}

test("keyboard focus contrasts with both dark and chartreuse surfaces", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/");
  for (const selector of [
    ".desktop-cta",
    ".hero-aside .button",
    ".closing .button",
  ]) {
    const link = page.locator(selector);
    for (let step = 0; step < 20; step++) {
      await page.keyboard.press("Tab");
      if (await link.evaluate((el) => el === document.activeElement)) break;
    }
    await expect(link).toBeFocused();
    const indicator = await link.evaluate((el) => {
      let ancestor = el.parentElement;
      while (ancestor) {
        const background = getComputedStyle(ancestor).backgroundColor;
        if (background !== "rgba(0, 0, 0, 0)" && background !== "transparent") {
          const style = getComputedStyle(el);
          return {
            visible: el.matches(":focus-visible"),
            color: style.outlineColor,
            width: parseFloat(style.outlineWidth),
            style: style.outlineStyle,
            background,
          };
        }
        ancestor = ancestor.parentElement;
      }
      throw new Error("No opaque surface found for the focus indicator");
    });
    expect(indicator.visible).toBe(true);
    expect(indicator.width).toBeGreaterThanOrEqual(2);
    expect(indicator.style).not.toBe("none");
    expect(
      contrast(indicator.color, indicator.background),
    ).toBeGreaterThanOrEqual(3);
  }
});

test("map caption meets WCAG AA contrast for normal text", async ({ page }) => {
  await page.goto("/");
  const caption = page.getByText("AN OPEN FIELD OF POSSIBILITY", {
    exact: true,
  });
  const colors = await caption.evaluate((el) => ({
    foreground: getComputedStyle(el).color,
    background: getComputedStyle(document.body).backgroundColor,
  }));
  expect(contrast(colors.foreground, colors.background)).toBeGreaterThanOrEqual(
    4.5,
  );
});

test("drawer releases scroll and focus locks across resize, close, and navigation", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/ready", (route) =>
    route.fulfill({ json: { status: "ready", database: "connected" } }),
  );
  await page.goto("/workspace");
  const originalOverflow = await page.evaluate(
    () => document.body.style.overflow,
  );
  const toggle = page.locator(".mobile-sidebar-button");
  const sidebar = page.locator(".workspace-sidebar");
  await toggle.click();
  await expect(page.locator("body")).toHaveCSS("overflow", "hidden");
  await page.setViewportSize({ width: 1280, height: 700 });
  await expect(sidebar).not.toHaveClass(/sidebar-open/);
  await expect
    .poll(() => page.evaluate(() => document.body.style.overflow))
    .toBe(originalOverflow);
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await page.mouse.move(1000, 500);
  await page.mouse.wheel(0, 400);
  await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(0);
  await page.getByRole("link", { name: "Back to Atlas", exact: true }).focus();
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("button", { name: "Log out" }),
  ).toBeFocused();

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(sidebar).toBeHidden();
  await toggle.click();
  await expect(page.locator("body")).toHaveCSS("overflow", "hidden");
  await page.keyboard.press("Escape");
  await expect(toggle).toBeFocused();
  await expect
    .poll(() => page.evaluate(() => document.body.style.overflow))
    .toBe(originalOverflow);

  await toggle.click();
  await sidebar
    .getByRole("button", { name: "Close workspace navigation", exact: true })
    .click();
  await expect
    .poll(() => page.evaluate(() => document.body.style.overflow))
    .toBe(originalOverflow);
  await toggle.click();
  await page.locator(".sidebar-scrim").click({ position: { x: 350, y: 300 } });
  await expect
    .poll(() => page.evaluate(() => document.body.style.overflow))
    .toBe(originalOverflow);

  await toggle.click();
  await page.getByRole("link", { name: "Back to Atlas", exact: true }).click();
  await expect(page).toHaveURL("/");
  await expect
    .poll(() => page.evaluate(() => document.body.style.overflow))
    .toBe(originalOverflow);
});
