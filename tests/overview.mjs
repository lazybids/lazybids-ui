import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch({
  args: ["--enable-unsafe-swiftshader"],
});
try {
  const page = await browser.newPage();
  const errors = [],
    files = [];
  page.setDefaultTimeout(9000);
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("request", (r) => {
    if (r.url().includes("/files/")) files.push(r.url());
  });
  await page.goto(
    process.argv[2] + "/html/dataset/3/subject/sub-01/session/ses-A",
  );
  const overview = page.locator("lb-overview");
  await overview.locator(".label", { hasText: "EEG Fp1" }).waitFor();
  await overview.getByText("Next channels").click();
  await overview.locator(".label", { hasText: "EEG O1" }).waitFor();
  await page.getByText("Open sub-01_ses-A_T1w", { exact: true }).waitFor();
  assert.equal(files.length, 0);
  for (const name of ["T1w", "task-focus_bold"])
    await page.getByText("Open sub-01_ses-A_" + name, { exact: true }).click();
  await page.waitForFunction(
    () => document.querySelectorAll("canvas[data-loaded]").length === 2,
  );
  assert.equal(files.length, 2);
  await overview.locator("input").fill("6");
  assert.equal(
    await page.locator('canvas[id$="bold"]').getAttribute("data-frame"),
    "6",
  );
  await page.locator("[data-frame-slider]").fill("12");
  assert.equal(await overview.locator("input").inputValue(), "12");
  const base = page.locator('canvas[id$="T1w"]');
  const before = await base.screenshot();
  const select = page.locator("[data-layer]");
  await select.selectOption({ index: 1 });
  await page.getByText(/5 labels/).waitFor();
  assert.ok(!before.equals(await base.screenshot()));
  await page.locator("[data-opacity]").fill("30");
  await select.selectOption({ index: 0 });
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
