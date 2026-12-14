// Browser test for the "Key questions" view: real Edge, real backend, real data.
//   NODE_PATH=C:/sgai/e2e/node_modules node frontend/e2e/answers.e2e.cjs [screenshot.png]
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");

(async () => {
  const b = await chromium.launch({ executablePath: "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", headless: true, args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
  const p = await b.newPage({ viewport: { width: 1600, height: 980 } });
  const errors = [];
  p.on("pageerror", (e) => errors.push(String(e)));
  await p.goto(process.env.APP_URL ?? "http://127.0.0.1:5173/");
  await p.waitForFunction(() => window.__map && window.__map.loaded());

  await p.click('button.navbtn:has-text("Key questions")');
  await p.waitForSelector('section[aria-label="Question 7"]', { timeout: 60000 });
  for (let n = 1; n <= 7; n++) assert.equal(await p.locator(`section[aria-label="Question ${n}"]`).count(), 1, `question ${n} card`);
  const text = await p.textContent("aside.answers");
  // Each of the seven questions is present verbatim and carries a status badge.
  for (const q of ["How much solar PV capacity is already installed?", "Where are the solar installations located?", "rooftops versus on the ground", "Which provinces have the highest solar capacity?",
                   "missing from OpenStreetMap", "size and orientation", "How reliable are these estimates"]) assert.ok(text.includes(q), q);
  assert.ok((await p.locator("aside.answers .abadge").count()) >= 7);

  // Q1 matches the API; Q4 lists provinces; Q5 shows the not-available AI line and a what-if control; Q6 states orientation is not tilt/facing.
  const api = await (await p.request.get("http://127.0.0.1:8011/api/answers/region")).json();
  const big = await p.textContent('section[aria-label="Question 1"] .big');
  assert.ok(big.includes(api.q1.capacity_mwp_q05_q50_q95[1].toFixed(1)), "Q1 number equals API: " + big);
  assert.ok((await p.textContent('section[aria-label="Question 4"]')).includes("Punjab"));
  assert.ok((await p.textContent('section[aria-label="Question 5"]')).includes("missing from OpenStreetMap"));
  assert.ok((await p.textContent('section[aria-label="Question 6"]')).includes("NOT the module tilt"));
  const before = await p.textContent('section[aria-label="Question 5"] p.small >> nth=-1');
  await p.locator('input[aria-label="Assumed OSM recall"]').fill("0.25");
  await p.waitForTimeout(300);
  const after = await p.textContent('section[aria-label="Question 5"] p.small >> nth=-1');
  assert.notEqual(before, after, "what-if text should react to the slider");
  assert.ok(after.includes("not a measurement"));

  // Region map layer.
  await p.evaluate(() => window.__map.jumpTo({ center: [73.03, 33.68], zoom: 12.5 }));
  await p.locator('section[aria-label="Question 2"] input[type=checkbox]').check();
  // Layers are drawn only inside a drawn area: with no area, the region PV layer must stay empty.
  await p.waitForTimeout(4000);
  const n = await p.evaluate(() => window.__map.queryRenderedFeatures({ layers: ["pvregion-fill"] }).length);
  console.log("region PV features rendered with no drawn area:", n);
  assert.equal(n, 0, "nothing is drawn outside a drawn area");
  await p.screenshot({ path: process.argv[2] ?? "answers.png" });
  assert.deepEqual(errors, []);
  await b.close();
  console.log("ANSWERS E2E PASSED");
})().catch((e) => { console.error("E2E FAILED:", e); process.exit(1); });
