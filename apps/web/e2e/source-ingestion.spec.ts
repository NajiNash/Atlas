import { expect, test } from "@playwright/test";

const fixtureUrl = "https://example.org/atlas-m03-fixture";

function pdfFixture(): Buffer {
  const content = (line: string) => {
    const data = `BT /F1 12 Tf 72 700 Td (${line}) Tj ET`;
    return `<< /Length ${Buffer.byteLength(data)} >>\nstream\n${data}\nendstream`;
  };
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 6 0 R >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 7 0 R >>",
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    content("Field notes begin at the river crossing."),
    content("Page two records the ridge elevation."),
  ];
  let document = "%PDF-1.4\n";
  const offsets = objects.map((object, index) => {
    const offset = Buffer.byteLength(document);
    document += `${index + 1} 0 obj\n${object}\nendobj\n`;
    return offset;
  });
  const xref = Buffer.byteLength(document);
  document += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  for (const offset of offsets)
    document += `${String(offset).padStart(10, "0")} 00000 n \n`;
  document += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(document);
}

test("authenticates, processes PDFs and webpages, and isolates and deletes sources", async ({
  page,
  browser,
  isMobile,
}) => {
  test.skip(
    !process.env.ATLAS_INGESTION_E2E,
    "Run against the Compose ingestion fixture worker",
  );
  test.setTimeout(100000);
  const password = "a long coastal survey passphrase";
  await page.goto("/register");
  await page
    .getByLabel("Email address")
    .fill(`ingestion-${crypto.randomUUID()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByLabel("Create a workspace").fill("Coastal field log");
  await page.getByRole("button", { name: "Create workspace" }).click();
  const library = page.getByRole("region", { name: "Source library" });
  await expect(
    library.getByText("No sources in this workspace yet."),
  ).toBeVisible();
  const workspace = new URL(page.url()).searchParams.get("workspace");
  expect(workspace).toBeTruthy();
  const base = `/api/atlas/workspaces/${workspace}/sources`;
  const file = {
    name: "Coastal field log.pdf",
    mimeType: "application/pdf",
    buffer: pdfFixture(),
  };

  const csrf = await page.request.post(base + "/upload", {
    headers: { Origin: "http://localhost:3000" },
    multipart: { file },
  });
  expect(csrf.status()).toBe(403);
  const foreign = await page.request.post(base + "/upload", {
    headers: { Origin: "https://untrusted.example.org", "X-Atlas-CSRF": "1" },
    multipart: { file },
  });
  expect(foreign.status()).toBe(403);

  await library.getByLabel("Text-based PDF").setInputFiles(file);
  const uploaded = page.waitForResponse((response) =>
    response.url().endsWith(base + "/upload"),
  );
  await library.getByRole("button", { name: "Upload PDF" }).click();
  const accepted = await uploaded;
  expect(accepted.status()).toBe(202);
  const pdf = await accepted.json();
  expect(pdf.status).toBe("queued");
  const pdfCard = library
    .locator(".source-entry")
    .filter({ hasText: "Coastal field log.pdf" });
  await expect(pdfCard.getByText("Ready", { exact: true })).toBeVisible({
    timeout: 45000,
  });
  await pdfCard.getByRole("button", { name: /Read excerpts/ }).click();
  await expect(library.getByText("EXCERPT 02 / PAGE 2")).toBeVisible();
  await expect(
    library.getByText("Page two records the ridge elevation."),
  ).toBeVisible();

  await library.getByLabel("Public webpage").fill(fixtureUrl);
  await library.getByRole("button", { name: "Add webpage" }).click();
  const webCard = library
    .locator(".source-entry")
    .filter({ hasText: "Atlas Coastal Survey" });
  await expect(webCard.getByText("Ready", { exact: true })).toBeVisible({
    timeout: 45000,
  });
  await expect(webCard).toContainText(fixtureUrl + "/final");
  await webCard.getByRole("button", { name: /Read excerpts/ }).click();
  await expect(
    library.getByText(/records the northern shoreline/),
  ).toBeVisible();
  await expect(
    library.getByRole("heading", { name: "Atlas Coastal Survey" }).last(),
  ).toBeFocused();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await library.screenshot({
    path: `test-results/m03-library-${isMobile ? "mobile" : "desktop"}.png`,
  });

  await page.reload();
  await expect(pdfCard.getByText("Ready", { exact: true })).toBeVisible();
  await expect(webCard.getByText("Ready", { exact: true })).toBeVisible();

  await page.getByLabel("Create a workspace").fill("Separate archive");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(
    library.getByText("No sources in this workspace yet."),
  ).toBeVisible();
  await expect(pdfCard).toHaveCount(0);
  await page.getByLabel("Selected workspace").selectOption(workspace!);
  await expect(pdfCard.getByText("Ready", { exact: true })).toBeVisible();

  const outsider = await browser.newContext({
    baseURL: "http://localhost:3000",
  });
  try {
    const registered = await outsider.request.post("/api/atlas/auth/register", {
      headers: { Origin: "http://localhost:3000", "X-Atlas-CSRF": "1" },
      data: { email: `other-${crypto.randomUUID()}@example.com`, password },
    });
    expect(registered.status()).toBe(201);
    expect(
      (await outsider.request.get(`${base}/${pdf.id}/chunks`)).status(),
    ).toBe(404);
    expect((await outsider.request.get(base)).status()).toBe(404);
  } finally {
    await outsider.close();
  }

  const remove = pdfCard.getByRole("button", { name: /Delete source/ });
  await remove.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Delete this source?" });
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).not.toBeVisible();
  await expect(remove).toBeFocused();
  await remove.click();
  await dialog
    .getByRole("button", { name: "Permanently delete source" })
    .click();
  await expect(pdfCard).toHaveCount(0);
  expect((await page.request.get(`${base}/${pdf.id}`)).status()).toBe(404);

  await library.getByLabel("Text-based PDF").setInputFiles({
    name: "invalid.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("Not a PDF"),
  });
  await library.getByRole("button", { name: "Upload PDF" }).click();
  await expect(library.getByRole("alert")).toHaveText(
    "Select a nonempty PDF file.",
  );
});
