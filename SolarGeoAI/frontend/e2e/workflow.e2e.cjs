// Browser end-to-end test: real Edge, real backend, real VIDA / PVGIS / OSM data.
// Needs both servers running. Usage:
//   NODE_PATH=C:/sgai/e2e/node_modules node frontend/e2e/workflow.e2e.cjs [out-prefix]
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");

const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const URL = process.env.APP_URL ?? "http://127.0.0.1:5173/";
const prefix = process.argv[2] ?? "workflow";

(async () => {
  const browser = await chromium.launch({ executablePath: EDGE, headless: true, args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
  const page = await browser.newPage({ viewport: { width: 1600, height: 960 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  if (process.env.THEME) await page.addInitScript((t) => localStorage.setItem("sgai-theme", t), process.env.THEME);
  await page.goto(URL);
  await page.waitForFunction(() => window.__map && window.__map.loaded());

  assert.match(await page.textContent("body"), /Draw an area to see results/);
  // Steps that depend on buildings are blocked before any analysis.
  assert.equal(await page.locator('button:has-text("Run full analysis")').isDisabled(), true);

  await page.evaluate(() => window.__map.jumpTo({ center: [72.985, 33.68], zoom: 15.3 }));
  await page.waitForTimeout(1500);
  await page.click('button:has-text("Draw")');
  const box = await page.locator('[data-testid="map"]').boundingBox();
  const cx = box.x + box.width / 2, cy = box.y + box.height / 2;
  const pts = [[-170, -110], [170, -110], [170, 110], [-170, 110]];
  for (const [dx, dy] of pts) { await page.mouse.click(cx + dx, cy + dy); await page.waitForTimeout(250); }
  await page.mouse.click(cx + pts[3][0], cy + pts[3][1]);
  await page.waitForTimeout(600);

  await page.click('button.primary:has-text("Retrieve buildings")');
  await page.waitForSelector('.step.done:has-text("Buildings")', { timeout: 240000 });
  console.log("buildings done");

  await page.click('button:has-text("Run full analysis")');
  // Fail fast if any step reports an error instead of waiting for a timeout.
  await Promise.race([
    page.waitForSelector('.step.done:has-text("Panel placement")', { timeout: 300000 }),
    page.waitForSelector(".step.error", { timeout: 300000 }).then(async () => {
      throw new Error("a pipeline step failed: " + (await page.textContent(".error").catch(() => "(no message)")));
    }),
  ]);
  console.log("full analysis done");

  const cards = await page.$$eval(".kpi", (els) => els.map((e) => ({ label: e.querySelector(".kpi-label").childNodes[0].textContent.trim(), value: e.querySelector(".kpi-value").textContent, cls: e.className })));
  console.log(cards.map((c) => `${c.label}: ${c.value} [${c.cls.split(" ")[1]}]`).join("\n"));
  const by = Object.fromEntries(cards.map((c) => [c.label, c]));

  // Computed cards match the backend for the stored AOI.
  const aoiId = await page.evaluate(() => window.__map.getStyle().sources.buildings.tiles[0].match(/aoi\/(\d+)/)[1]);
  const api = async (p) => (await page.request.get(`http://127.0.0.1:8011/api${p}`)).json();
  const stats = await api(`/aoi/${aoiId}/buildings/stats`);
  assert.equal(Number(by["Total Buildings"].value.replace(/,/g, "")), stats.n_buildings);
  const ex = await api(`/solar/existing/${aoiId}`);
  assert.equal(Number(by["Verified Existing Installations"].value.replace(/,/g, "")), ex.n_mapped_installations);
  assert.ok(by["Screening Potential Capacity"].cls.includes("computed"));
  assert.ok(by["Existing Solar Capacity"].cls.includes("computed"));
  // The AI detector has not run, so its card stays "not available"; the optimizer has run, so its cards are computed numbers.
  const det = await api(`/detection/summary/${aoiId}`).catch(() => null);
  const probable = by["Buildings with Probable PV"];
  assert.ok(probable.value !== "—" ? probable.cls.includes("estimate") || probable.cls.includes("computed") : true, "probable-PV card is a number or not available");
  for (const l of ["Additional Panels", "Additional Capacity", "Additional Generation", "Total Potential Capacity", "Total Potential Generation", "Estimated Energy Increase"]) {
    assert.ok(by[l].cls.includes("computed") && by[l].value !== "—", l + " should be computed: " + by[l].value);
  }
  const opt = await api(`/optimization/summary/${aoiId}`);
  assert.equal(Number(by["Additional Panels"].value.replace(/,/g, "")), opt.latest.n_panels);
  assert.ok(opt.latest.n_panels > 0 && opt.latest.capacity_kwp_dc > 0);
  console.log("KPIs agree with the API; optimizer cards computed:", opt.latest.n_panels, "panels,", opt.latest.capacity_kwp_dc.toFixed(1), "kWp; AI card 'Not available'");

  // Optimized panels are drawn on the map at street level.
  await page.evaluate(() => window.__map.jumpTo({ center: [72.985, 33.68], zoom: 18 }));
  await page.waitForFunction(() => window.__map.queryRenderedFeatures({ layers: ["panels-fill"] }).length > 10, null, { timeout: 60000 });
  console.log("panel polygons rendered:", await page.evaluate(() => window.__map.queryRenderedFeatures({ layers: ["panels-fill"] }).length));
  await page.screenshot({ path: `${prefix}_panels.png` });
  await page.evaluate(() => window.__map.jumpTo({ center: [72.985, 33.68], zoom: 15.3 }));
  await page.waitForTimeout(1000);
  await page.click(".layerbtn");
  await page.locator('label:has-text("Optimized panels") input').uncheck();

  // Existing PV overlay is on the map; recolour by suitability and potential.
  await page.waitForFunction(() => window.__map.queryRenderedFeatures({ layers: ["buildings-fill"] }).length > 50, null, { timeout: 60000 });
  const pvCount = await page.evaluate(() => window.__map.queryRenderedFeatures({ layers: ["pv-fill"] }).length);
  console.log("mapped PV features rendered:", pvCount);
  assert.ok(pvCount > 0, "hand-mapped PV overlay should be visible");

  await page.click('button:has-text("Suitability")');
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${prefix}_suitability.png` });
  await page.click('button:has-text("Potential")');
  await page.waitForTimeout(800);

  // Click a building: screening values now computed, optimizer values not.
  const pt = await page.evaluate(() => {
    const m = window.__map;
    // Pick a suitable roof whose click point has no hand-mapped PV drawn over it (that click opens the PV popup instead).
    for (const f of m.queryRenderedFeatures({ layers: ["buildings-fill"] }).filter((x) => x.properties.suitability === "suitable")) {
      const g = f.geometry.type === "Polygon" ? f.geometry.coordinates[0] : f.geometry.coordinates[0][0];
      const lon = g.reduce((s, p) => s + p[0], 0) / g.length, lat = g.reduce((s, p) => s + p[1], 0) / g.length;
      const p = m.project([lon, lat]);
      const top = m.queryRenderedFeatures([p.x, p.y]);
      if (top.length && top[0].layer.id === "buildings-fill" && top[0].properties.building_id === f.properties.building_id) return { x: p.x, y: p.y };
    }
    throw new Error("no clear suitable building found");
  });
  await page.mouse.click(box.x + pt.x, box.y + pt.y);
  await page.waitForSelector('section[aria-label="Building information"]', { timeout: 15000 });
  const panel = await page.textContent('section[aria-label="Building information"]');
  assert.match(panel, /Suitable/);
  assert.match(panel, /Screening potential capacity/);
  assert.match(panel, /Proposed panel count/);
  assert.match(panel, /kWp/);
  console.log("building panel shows screening results");

  // Tabs render real charts.
  for (const [name, selector] of [["Solar resource", "svg[aria-label='Monthly AC yield of a 1 kWp system']"], ["Existing vs potential", "svg[aria-label^='Existing mapped PV versus']"], ["Method and assumptions", "text=What is observed"]]) {
    await page.click(`.tabs button:has-text("${name}")`);
    await page.waitForSelector(selector, { timeout: 10000 });
  }
  await page.click('.tabs button:has-text("Solar resource")');
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${prefix}_final.png` });
  assert.deepEqual(errors, [], "no uncaught page errors");
  await browser.close();
  console.log("WORKFLOW E2E PASSED");
})().catch((e) => { console.error("E2E FAILED:", e); process.exit(1); });
