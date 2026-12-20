/**
 * Renders the two diagrams, and photographs the running workspace.
 *
 *   node docs/shots.mjs diagrams            # docs/architecture.png, docs/control-loop.png
 *   node docs/shots.mjs screens <runId>     # docs/shot-*.png, against a live app
 *
 * Screens need the API on :8000 and the browser app on :5173, and a run that
 * has already been built -- `python -m backend.demo --fresh` makes one.
 */
import { chromium } from "playwright-core";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const HERE = dirname(fileURLToPath(import.meta.url));
const APP = "http://localhost:5173";

async function browser() {
  return chromium.launch({ channel: "chrome", headless: true });
}

async function diagrams() {
  const b = await browser();
  for (const name of ["architecture", "control-loop"]) {
    // A short viewport with fullPage lets the capture end where the content
    // does, instead of padding it out to the viewport height.
    const page = await b.newPage({
      viewport: { width: 1680, height: 400 },
      deviceScaleFactor: 2,
    });
    await page.goto("file:///" + join(HERE, `${name}.html`).replace(/\\/g, "/"));
    await page.waitForLoadState("networkidle");
    await page.screenshot({ path: join(HERE, `${name}.png`), fullPage: true });
    console.log(`${name}.png`);
    await page.close();
  }
  await b.close();
}

/**
 * Enter by choosing a role, which is what DEMO_ROLES offers.
 *
 * The door is only reachable from a workspace route: "/" is the marketing
 * landing page and renders without a session at all.
 */
async function signIn(page, runId, title) {
  await page.goto(`${APP}/runs/${runId}/documents`, { waitUntil: "networkidle" });
  const card = page.getByRole("button", { name: new RegExp(title, "i") }).first();
  if (!(await card.isVisible().catch(() => false))) {
    throw new Error(`the ${title} door never appeared -- is DEMO_ROLES=true?`);
  }
  await card.click();
  await page.getByRole("button", { name: /^Yes, continue as/i }).click();
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(800);
}

async function screens(runId) {
  const b = await browser();
  const page = await b.newPage({
    viewport: { width: 1600, height: 1000 },
    deviceScaleFactor: 2,
  });

  await signIn(page, runId, "Reviewer");

  // Open the evidence pane: click-to-source is the thing worth photographing,
  // and an empty right-hand pane photographs as an empty right-hand pane.
  const openFirstVerified = async (p) => {
    // A field read straight out of the prospectus, so the pane shows a real
    // RHP page with the quoted sentence boxed. Not the filter tab, which is
    // also called "verified".
    const row = p.getByText("Basic EPS, FY2026", { exact: true }).first();
    await row.scrollIntoViewIfNeeded().catch(() => {});
    await row.click({ timeout: 5000 }).catch(() => {});
    // The page viewer rasterises a page of a 554-page PDF; that is slower than
    // the rest of the screen and is the part worth photographing.
    await p.getByText("Rendering the page", { exact: false })
      .waitFor({ state: "hidden", timeout: 45000 })
      .catch(() => {});
    await p.waitForTimeout(1500);
  };

  const shots = [
    ["landing", "", null],
    ["documents", `/runs/${runId}/documents`, null],
    ["extraction", `/runs/${runId}/extraction`, openFirstVerified],
    ["conflicts", `/runs/${runId}/conflicts`, null],
    ["calculations", `/runs/${runId}/calculations`, null],
    ["policy", `/runs/${runId}/policy`, null],
    ["outputs", `/runs/${runId}/outputs`, null],
    ["audit", `/runs/${runId}/audit`, null],
    ["scorecard", `/runs/${runId}/scorecard`, null],
  ];

  for (const [name, path, act] of shots) {
    await page.goto(APP + path, { waitUntil: "networkidle" });
    await page.waitForTimeout(1400);
    if (act) await act(page);
    await page.screenshot({ path: join(HERE, `shot-${name}.png`), fullPage: false });
    console.log(`shot-${name}.png`);
  }

  await b.close();
}

const [, , mode, arg] = process.argv;
if (mode === "diagrams") await diagrams();
else if (mode === "screens") await screens(arg || "run-tonbo-demo");
else {
  console.error("usage: node docs/shots.mjs diagrams | screens <runId>");
  process.exit(1);
}
