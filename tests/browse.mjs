import { chromium } from "playwright";
import assert from "node:assert/strict";

const origin = process.argv[2];
const browser = await chromium.launch({ args: ["--enable-unsafe-swiftshader"] });
try {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", error => {
    errors.push(error.message);
    console.error(error.message);
  });
  page.setDefaultTimeout(10000);
  await page.route("**/*", route => {
    if (new URL(route.request().url()).origin === origin) return route.continue();
    return route.abort();
  });
  await page.goto(origin);
  await page.locator("#card_2 a").first().click();
  await page.waitForURL(origin + "/html/dataset/2");
  await page.getByText("sub-01", {exact: true}).first().click();
  await page.waitForURL(origin + "/html/dataset/2/subject/sub-01");
  await page.getByText("ses-B", {exact: true}).first().click();
  await page.locator("#sub-01_ses-B_T1w").waitFor();
  await page.waitForFunction(() => document.querySelectorAll("canvas[data-loaded]").length === 2);
  await page.locator("#multiplanar").check();
  await page.locator("#SyncToggle").uncheck();
  await page.goto(origin + "/admin");
  await page.locator("[name=budget_bytes]").fill("12");
  await page.getByLabel("Budget unit").selectOption(String(2 ** 30));
  await page.getByText("Save budget").click();
  await page.getByText(/12.00 GiB available/).waitFor();
  await page.locator("[name=label]").first().fill("Baseline");
  await page.locator("[name=preserve]").first().check();
  await page.getByText("Capture", {exact: true}).first().click();
  const tree = page.locator("#versions-1");
  await tree.getByText(/Baseline/).waitFor();
  await tree.getByText("Remove version").click();
  await tree.locator("[name=confirm]").fill("1");
  await tree.getByText("Delete version").click();
  await tree.getByText(/Removed/).waitFor();
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
