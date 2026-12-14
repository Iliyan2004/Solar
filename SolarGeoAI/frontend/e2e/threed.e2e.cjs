// E2E for the 3D view, sun/weather panel and energy planner (real backend data, real Open-Meteo forecast).
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const URL = process.env.APP_URL ?? "http://127.0.0.1:5173/";
const prefix = process.argv[2] ?? "threed";
(async () => {
  const browser = await chromium.launch({ executablePath: EDGE, headless: true, args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
  const page = await browser.newPage({ viewport: { width: 1600, height: 960 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(URL);
  await page.waitForFunction(() => window.__map && window.__map.loaded());
  await page.evaluate(() => window.__map.jumpTo({ center: [72.985, 33.68], zoom: 15.6 }));
  await page.waitForTimeout(1200);
  await page.click('button:has-text("Draw")');
  const box = await page.locator('[data-testid="map"]').boundingBox();
  const cx = box.x + box.width / 2, cy = box.y + box.height / 2;
  const pts = [[-130, -90], [130, -90], [130, 90], [-130, 90]];
  for (const [dx, dy] of pts) { await page.mouse.click(cx + dx, cy + dy); await page.waitForTimeout(250); }
  await page.mouse.click(cx + pts[3][0], cy + pts[3][1]);
  await page.waitForTimeout(600);
  await page.click('button.primary:has-text("Retrieve buildings")');
  await page.waitForSelector('.step.done:has-text("Buildings")', { timeout: 240000 });
  await page.click('button:has-text("Run full analysis")');
  await Promise.race([
    page.waitForSelector('.step.done:has-text("Panel placement")', { timeout: 400000 }),
    page.waitForSelector(".step.error", { timeout: 400000 }).then(() => { throw new Error("pipeline step failed"); }),
  ]);
  console.log("analysis done");

  // cycles tab from the stored series
  await page.click('.tabs button:has-text("Daily and seasonal cycles")');
  await page.waitForSelector("svg[aria-label^='Mean modelled PV output']", { timeout: 60000 });
  console.log("cycles chart rendered");

  // 3D
  await page.click('button.navbtn:has-text("3D view")');
  await page.waitForFunction(() => window.__map.getLayer("s3-bld") && window.__map.getPitch() > 40, null, { timeout: 60000 });
  await page.click('button.navbtn:has-text("Sun and weather")');
  await page.waitForSelector('section[aria-label="Sun and weather controls"]');
  // noon vs late afternoon: the sun elevation read-out changes and shadows exist when the sun is up
  await page.locator('input[type=range]').first().fill("12");
  await page.waitForTimeout(800);
  const txt1 = await page.textContent('section[aria-label="Sun and weather controls"]');
  const alt1 = Number(/Sun elevation\s*(-?[\d.]+)/.exec(txt1)[1]);
  assert.ok(alt1 > 20 && alt1 < 80, "noon elevation plausible: " + alt1);
  const nShadow = await page.evaluate(() => window.__map.getSource("s3-shadow")._data.features.length);
  assert.ok(nShadow > 50, "ground shadows computed: " + nShadow);
  await page.locator('input[type=range]').first().fill("23");
  await page.waitForTimeout(800);
  const nShadowNight = await page.evaluate(() => window.__map.getSource("s3-shadow")._data.features.length);
  assert.equal(nShadowNight, 0, "no shadows at night");
  await page.locator('input[type=range]').first().fill("15.5");
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${prefix}_3d.png` });
  // Panels and existing PV are drawn in 3D (native fill-extrusions), and the Layers switches control the 3D scene.
  const s3 = await page.evaluate(() => window.__s3);
  console.log("3D panel strips / PV slabs:", JSON.stringify(s3));
  assert.ok(s3 && s3.strips > 0 && s3.slabs > 0, "panels and existing PV present in 3D");
  await page.evaluate(() => {
    const f = window.__map.getSource("s3-p")._data.features[0].geometry.coordinates[0][0];
    window.__map.jumpTo({ center: f, zoom: 19.2, pitch: 55, bearing: -25 });
  });
  await page.waitForTimeout(2500);
  const nVis = await page.evaluate(() => window.__map.queryRenderedFeatures({ layers: ["s3-panels"] }).length);
  console.log("panel strips rendered on screen:", nVis);
  assert.ok(nVis > 0, "panels rendered in 3D");
  await page.screenshot({ path: `${prefix}_3d_panels.png` });
  await page.click(".layerbtn");
  await page.locator('.layerpop label:has-text("Buildings") input').uncheck();
  await page.waitForTimeout(600);
  assert.equal(await page.evaluate(() => window.__map.getLayoutProperty("s3-bld", "visibility")), "none", "buildings hidden in 3D");
  await page.screenshot({ path: `${prefix}_3d_nobuildings.png` });
  await page.locator('.layerpop label:has-text("Buildings") input').check();
  await page.click(".layerbtn");
  console.log("3D layer switches ok");
  const t2 = await page.textContent('section[aria-label="Sun and weather controls"]');
  assert.match(t2, /Cloud cover shown/);
  console.log("3D + sun ok; shadows:", nShadow, "forecast table:", /Forecast air temp/.test(t2));

  // planner
  await page.click('button.navbtn:has-text("Energy planner")');
  await page.selectOption('select[aria-label="Add appliance"]', { label: "Split AC 1.5 ton (inverter) (1400 W)" });
  await page.selectOption('select[aria-label="Add appliance"]', { label: "Refrigerator (inverter) (150 W)" });
  await page.fill('.planner input[type=number][min="1"]:near(:text("households"))', "10").catch(() => {});
  await page.click('button:has-text("Recommend where and how much")');
  await page.waitForSelector('[aria-label="Planner results"]', { timeout: 90000 });
  const pr = await page.textContent('[aria-label="Planner results"]');
  assert.match(pr, /Recommended PV/);
  assert.match(pr, /Where/);
  const hl = await page.evaluate(() => window.__map.getPaintProperty("s3-bld", "fill-extrusion-color"));
  assert.ok(JSON.stringify(hl).includes("#38bdf8"), "recommended roofs highlighted");
  await page.screenshot({ path: `${prefix}_planner.png` });
  console.log("planner ok");

  // back to 2D restores the map
  await page.click('button.navbtn:has-text("2D map")');
  await page.waitForFunction(() => !window.__map.getLayer("s3-bld") && window.__map.getLayer("buildings-fill"), null, { timeout: 20000 });
  assert.deepEqual(errors, [], "no page errors");
  await browser.close();
  console.log("THREED E2E PASSED");
})().catch((e) => { console.error("E2E FAILED:", e); process.exit(1); });
