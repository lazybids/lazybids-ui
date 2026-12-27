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
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
