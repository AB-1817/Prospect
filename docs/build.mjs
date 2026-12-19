import { chromium } from "playwright-core";

const [, , html, pdf] = process.argv;
const browser = await chromium.launch({ channel: "chrome", headless: true });
const page = await browser.newPage({ viewport: { width: 1600, height: 900 } });
await page.goto("file:///" + html.replace(/\\/g, "/"));
await page.waitForLoadState("networkidle");
await page.addStyleTag({
  content: ".slide + .slide{margin-top:0} body{background:#fff}",
});
await page.pdf({
  path: pdf,
  width: "1600px",
  height: "900px",
  printBackground: true,
  pageRanges: "1-11",
});
console.log("pdf written");
await browser.close();
