import { useCallback, useEffect, useRef, useState } from "react";
import AnswersPanel from "./components/AnswersPanel";
import AnalysisPanel, { DEFAULT_OPT, DEFAULT_PARAMS, type StepInfo, type StepKey, type StepState } from "./components/AnalysisPanel";
import BuildingPanel from "./components/BuildingPanel";
import KpiPanel from "./components/KpiPanel";
import Legend from "./components/Legend";
import MapView, { type Basemap, type MapHandle } from "./components/MapView";
import ResultsTabs from "./components/ResultsTabs";
import SearchBox from "./components/SearchBox";
import PlannerPanel from "./components/PlannerPanel";
import SunPanel from "./components/SunPanel";
import Info from "./components/Info";
import InventoryPanel, { type InvLayer } from "./components/InventoryPanel";
import type { Sun } from "./lib/sun";
import type { ColorMode, Ramp } from "./layers/buildingStyle";
import { api, pollJob } from "./services/api";
import type { DetectionSummary, Cycles, Forecast, Scene3D, OptParams, OptSummary, Answers, AOI, BuildingDetail, BuildingStats, ExistingResult, FeatureCollection, Geometry, Job, Metric, ResourceInfo, RoofParams, RoofResult } from "./types/api";

type Phase = "idle" | "drawn" | "creating" | "acquiring" | "ready" | "error";

/** Coordinates rounded to ~1 cm, so the draw tool re-emitting the same polygon is not treated as an edit. */
function geometryKey(g: Geometry): string {
  const r = (g as { coordinates: number[][][] }).coordinates[0].map((p) => `${p[0].toFixed(7)},${p[1].toFixed(7)}`);
  return r.join(";");
}

type Theme = "dark" | "light";
function initialTheme(): Theme {
  try {
    const s = localStorage.getItem("sgai-theme");
    if (s === "dark" || s === "light") return s;
  } catch { /* storage blocked: fall through */ }
  return window.matchMedia?.("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

export default function App() {
  const map = useRef<MapHandle>(null);
  const [theme, setTheme] = useState<Theme>(initialTheme);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("sgai-theme", theme); } catch { /* ignore */ }
  }, [theme]);
  const [basemap, setBasemap] = useState<Basemap>("osm");
  const [showBuildings, setShowBuildings] = useState(true);
  const [showExisting, setShowExisting] = useState(true);
  const [showRegion, setShowRegion] = useState(true);
  const [colorMode, setColorMode] = useState<ColorMode>("size");
  const [region, setRegion] = useState<FeatureCollection | null>(null);
  const [drawn, setDrawn] = useState<Geometry | null>(null);
  const [aoi, setAoi] = useState<AOI | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [error, setError] = useState<string | null>(null);
  const [stats, setStats] = useState<BuildingStats | null>(null);
  const [cards, setCards] = useState<Metric[] | null>(null);
  const [resource, setResource] = useState<ResourceInfo | null>(null);
  const [existing, setExisting] = useState<ExistingResult | null>(null);
  const [roofs, setRoofs] = useState<RoofResult | null>(null);
  const [detections, setDetections] = useState<FeatureCollection | null>(null);
  const [params, setParams] = useState<RoofParams>(DEFAULT_PARAMS);
  const [stepState, setStepState] = useState<Record<StepKey, StepState>>({ buildings: "idle", resource: "idle", existing: "idle", roofs: "idle", optimize: "idle" });
  const [stepJob, setStepJob] = useState<{ key: StepKey; job: Job } | null>(null);
  const [tilesVersion, setTilesVersion] = useState("0");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [building, setBuilding] = useState<BuildingDetail | null>(null);
  const [panelOpen, setPanelOpen] = useState(true);
  const [layersOpen, setLayersOpen] = useState(false);
  const [dockOpen, setDockOpen] = useState(true);
  const [leftOpen, setLeftOpen] = useState(true);
  const [dockShown, setDockShown] = useState(true);
  const [legendOpen, setLegendOpen] = useState(true);
  const [invRamps, setInvRamps] = useState<Record<string, Ramp> | null>(null);
  const [opt, setOpt] = useState<OptParams>(DEFAULT_OPT);
  const [optSummary, setOptSummary] = useState<OptSummary | null>(null);
  const [showPanels, setShowPanels] = useState(true);
  const [panelsVersion, setPanelsVersion] = useState("");
  const [drawer, setDrawer] = useState<"answers" | "planner" | "inventory" | null>(null);
  const [invLayer, setInvLayer] = useState<InvLayer>("none");
  useEffect(() => {
    if (invLayer !== "none" && !invRamps) fetch("/api/inventory/surfaces").then((r) => (r.ok ? r.json() : null)).then((m) => m?.layers && setInvRamps(m.layers)).catch(() => undefined);
  }, [invLayer, invRamps]);
  const [scene, setScene] = useState<Scene3D | null>(null);
  const [sunOpen, setSunOpen] = useState(false);
  const [sun, setSun] = useState<Sun | null>(null);
  const [cloudPct, setCloudPct] = useState(0);
  const [cycles, setCycles] = useState<Cycles | null>(null);
  const [forecast, setForecast] = useState<Forecast | null>(null);
  const [forecastErr, setForecastErr] = useState<string | null>(null);
  const [hl, setHl] = useState<string[]>([]);
  const [detSum, setDetSum] = useState<DetectionSummary | null>(null);
  const [showFlagged, setShowFlagged] = useState(true);
  const [sceneBusy, setSceneBusy] = useState(false);
  const [scope, setScope] = useState<"region" | "aoi">("region");
  const [answers, setAnswers] = useState<Answers | null>(null);
  const [answersBusy, setAnswersBusy] = useState(false);
  const [answersError, setAnswersError] = useState<string | null>(null);
  const [showRegionPv, setShowRegionPv] = useState(false);
  const analysedKey = useRef<string | null>(null);
  const [edited, setEdited] = useState(false);

  useEffect(() => {
    api.regions().then(setRegion).catch((e) => setError(`Could not load the supported region: ${e.message}`));
  }, []);

  const onPolygon = useCallback((g: Geometry | null) => {
    setDrawn(g);
    if (g) {
      // Results stay on screen while a polygon is edited; only a real change marks them as belonging to the old area.
      setEdited(analysedKey.current !== null && geometryKey(g) !== analysedKey.current);
      setPhase((p) => (p === "idle" || p === "error" || p === "drawn" ? "drawn" : p));
    } else {
      setPhase((p) => (p === "drawn" ? "idle" : p));
    }
  }, []);

  const setStep = (k: StepKey, s: StepState) => setStepState((o) => ({ ...o, [k]: s }));

  async function refreshAll(id: number) {
    const [c, s] = await Promise.all([api.summary(id), api.stats(id).catch(() => null)]);
    setCards(c.cards);
    if (s) setStats(s);
    setTilesVersion(String(Date.now()));
  }

  async function analyse() {
    if (!drawn) return;
    analysedKey.current = geometryKey(drawn);
    setEdited(false);
    setError(null);
    setStats(null); setCards(null); setSelectedId(null); setBuilding(null);
    setResource(null); setExisting(null); setRoofs(null); setDetections(null);
    setStepState({ buildings: "running", resource: "idle", existing: "idle", roofs: "idle", optimize: "idle" });
    setOptSummary(null); setPanelsVersion("");
    setPhase("creating");
    try {
      const created = await api.createAoi(drawn, "Area of interest");
      setAoi(created);
      setPhase("acquiring");
      const j = await api.acquire(created.id);
      setStepJob({ key: "buildings", job: j });
      const done = await pollJob(j.id, (x) => setStepJob({ key: "buildings", job: x }));
      if (done.status === "failed") throw new Error(done.error ?? "Building retrieval failed");
      await refreshAll(created.id);
      setStep("buildings", "done");
      setPhase("ready");
    } catch (e) {
      setError((e as Error).message);
      setStep("buildings", "error");
      setPhase("error");
    } finally {
      setStepJob(null);
    }
  }

  async function runStep(key: StepKey, id = aoi?.id): Promise<boolean> {
    if (!id || key === "buildings") return false;
    setError(null);
    setStep(key, "running");
    try {
      const job = key === "resource" ? await api.runResource(id) : key === "existing" ? await api.runExisting(id) : key === "optimize" ? await api.runOptimization(id, opt) : await api.runRoofs(id, params);
      setStepJob({ key, job });
      const done = await pollJob(job.id, (x) => setStepJob({ key, job: x }));
      if (done.status === "failed") throw new Error(done.error ?? `${key} failed`);
      if (key === "resource") setResource(await api.resource(id));
      if (key === "existing") {
        setExisting(await api.existing(id));
        setDetections(await api.detections(id));
      }
      if (key === "roofs") setRoofs(await api.roofs(id));
      if (key === "optimize") {
        setOptSummary(await api.optimization(id));
        setPanelsVersion(done.id);
        setShowPanels(true);
      }
      await refreshAll(id);
      setStep(key, "done");
      return true;
    } catch (e) {
      setError(`${key}: ${(e as Error).message}`);
      setStep(key, "error");
      return false;
    } finally {
      setStepJob(null);
    }
  }

  async function runAll() {
    if (!aoi) return;
    for (const k of ["resource", "existing", "roofs", "optimize"] as const) if (!(await runStep(k, aoi.id))) return;
    setColorMode("suitability");
  }

  async function select(id: string | null) {
    setSelectedId(id);
    setBuilding(null);
    if (!id) return;
    try {
      setBuilding(await api.building(id));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  function clearArea() {
    map.current?.clearDraw();
    if (aoi) api.deleteAoi(aoi.id).catch(() => undefined);
    analysedKey.current = null;
    setEdited(false);
    setAoi(null); setStats(null); setCards(null); setStepJob(null); setSelectedId(null); setBuilding(null); setError(null);
    setResource(null); setExisting(null); setRoofs(null); setDetections(null);
    setStepState({ buildings: "idle", resource: "idle", existing: "idle", roofs: "idle", optimize: "idle" });
    setOptSummary(null); setPanelsVersion("");
    setPhase("idle");
  }

  // Key questions are recomputed from stored data whenever the drawer opens, the scope changes, or an analysis finishes.
  const resultsStamp = `${stepState.existing}|${stepState.roofs}|${aoi?.id ?? ""}`;
  useEffect(() => {
    if (drawer !== "answers") return;
    let alive = true;
    setAnswersBusy(true);
    setAnswersError(null);
    (scope === "aoi" && aoi ? api.answersAoi(aoi.id) : api.answersRegion())
      .then((a) => alive && setAnswers(a))
      .catch((e) => alive && setAnswersError(e.message))
      .finally(() => alive && setAnswersBusy(false));
    return () => { alive = false; };
  }, [drawer, scope, aoi, resultsStamp]);

  const optTilt = opt.orientation_mode === "east_west" ? 10 : opt.orientation_mode === "flush" ? 0 : opt.tilt_deg;
  const optAz = opt.orientation_mode === "east_west" ? 90 : opt.azimuth_deg;
  useEffect(() => {
    setCycles(null);
    if (aoi && resource) api.cycles(aoi.id, optTilt, optAz).then(setCycles).catch(() => setCycles(null));
  }, [aoi, resource, optTilt, optAz]);
  useEffect(() => {
    if (!sunOpen || !resource) return;
    setForecastErr(null);
    api.forecast(resource.lat, resource.lon, optTilt, optAz).then(setForecast).catch((e) => { setForecast(null); setForecastErr(e.message); });
  }, [sunOpen, resource, optTilt, optAz]);

  useEffect(() => {
    setDetSum(null);
    if (aoi && phase === "ready") api.detection(aoi.id).then(setDetSum).catch(() => setDetSum(null));
  }, [aoi, phase, tilesVersion]);

  async function toggle3d() {
    if (scene) { setScene(null); return; }
    if (!aoi) return;
    setSceneBusy(true);
    try { setScene(await api.scene3d(aoi.id)); } catch (e) { setError((e as Error).message); } finally { setSceneBusy(false); }
  }
  useEffect(() => { setScene(null); setHl([]); }, [aoi?.id, panelsVersion]);

  const busy = phase === "creating" || phase === "acquiring" || Object.values(stepState).includes("running");
  const ready = phase === "ready";
  const jobFor = (k: StepKey) => (stepJob?.key === k ? stepJob.job : null);

  const steps: StepInfo[] = [
    { key: "buildings", title: "Buildings", detail: stats ? `${stats.n_buildings.toLocaleString("en-US")} footprints (VIDA)` : "Draw an area, then retrieve", state: stepState.buildings, message: jobFor("buildings")?.message, progress: jobFor("buildings")?.progress },
    { key: "resource", title: "Solar resource", detail: resource ? `PVGIS-ERA5 ${resource.annual.ghi_kwh_m2_year.toFixed(0)} kWh/m²/yr GHI` : "PVGIS hourly 2005–2023 + pvlib", state: ready ? stepState.resource : "blocked", message: jobFor("resource")?.message, progress: jobFor("resource")?.progress },
    { key: "existing", title: "Existing PV (mapped)", detail: existing ? `${existing.n_mapped_installations} hand-mapped installations` : "OpenStreetMap, human-traced", state: ready && resource ? stepState.existing : "blocked", message: jobFor("existing")?.message, progress: jobFor("existing")?.progress },
    { key: "roofs", title: "Rooftop screening", detail: roofs ? `${roofs.n_by_suitability.suitable} suitable roofs` : "Setbacks, obstacles, capacity, Monte Carlo", state: ready && resource ? stepState.roofs : "blocked", message: jobFor("roofs")?.message, progress: jobFor("roofs")?.progress },
    { key: "optimize", title: "Panel placement", detail: optSummary ? `${optSummary.latest.n_panels.toLocaleString("en-US")} panels placed` : "OR-Tools layout on every roof", state: ready && resource && stepState.roofs === "done" ? stepState.optimize : "blocked", message: jobFor("optimize")?.message, progress: jobFor("optimize")?.progress },
  ];

  return (
    <div className={`app${cards && panelOpen ? "" : " no-summary"}${stats && dockShown ? (dockOpen ? "" : " dock-min") : " no-results"}${leftOpen ? "" : " left-closed"}`}>
      <header className="topbar">
        <div className="brand">
          <span className="sun" aria-hidden="true"><i /></span>
          <span className="brand-text">SOLAR<b>GEO</b>AI</span>
        </div>
        <SearchBox onPick={(h) => map.current?.flyToBounds([h.bbox[2], h.bbox[0], h.bbox[3], h.bbox[1]])} />
        <nav className="navgroup" aria-label="Views">
          <button className={`navbtn ${drawer === "inventory" ? "on" : ""}`} onClick={() => setDrawer(drawer === "inventory" ? null : "inventory")} aria-pressed={drawer === "inventory"}>Inventory</button>
          <button className={`navbtn ${drawer === "answers" ? "on" : ""}`} onClick={() => setDrawer(drawer === "answers" ? null : "answers")} aria-pressed={drawer === "answers"}>Key questions</button>
          <button className={`navbtn ${drawer === "planner" ? "on" : ""}`} onClick={() => setDrawer(drawer === "planner" ? null : "planner")} aria-pressed={drawer === "planner"}>Energy planner</button>
          <button className={`navbtn ${scene ? "on" : ""}`} disabled={!ready || sceneBusy} onClick={() => void toggle3d()} aria-pressed={!!scene}>{sceneBusy ? "Loading 3D…" : scene ? "2D map" : "3D view"}</button>
          <button className={`navbtn ${sunOpen ? "on" : ""}`} onClick={() => setSunOpen((o) => !o)} aria-pressed={sunOpen}>Sun and weather</button>
        </nav>
        <div className="topbar-right">
          {aoi && ready ? <span className="chip">Area {aoi.area_km2.toFixed(2)} km² · UTM {aoi.utm_epsg}</span> : null}
          <span className="chip ghostchip"><span className="live" />Islamabad</span>
          <button
            className={`themetoggle ${theme}`}
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
            aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
            title={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
          >
            <span className="knob" />
          </button>
        </div>
      </header>

      <aside className="left">
        <button className="panel-x" onClick={() => setLeftOpen(false)} aria-label="Close analysis panel" title="Close panel">×</button>
        <section className="panel">
          <h3>Area<Info>Draw a polygon inside the dashed Islamabad boundary (max 25 km²). Drag vertices to edit.</Info></h3>
          <div className="btnrow">
            <button onClick={() => { map.current?.startDraw(); setPhase("idle"); setError(null); }} disabled={busy}>✎ Draw</button>
            <button onClick={clearArea} disabled={busy || (!drawn && !aoi)} className="ghost">Delete</button>
          </div>
          <button className="primary" onClick={analyse} disabled={!drawn || busy || (ready && !edited)}>{ready ? "Retrieve again" : "Retrieve buildings"}</button>
          {edited && <p className="note warn">Outline changed<Info>The results shown are for the previous outline until you retrieve again.</Info></p>}
          {error && <p className="error" role="alert">{error}</p>}
        </section>

        <AnalysisPanel opt={opt} onOpt={setOpt} steps={steps} params={params} onParams={setParams} onRun={(k) => void runStep(k)} onRunAll={() => void runAll()} disabled={!ready || busy || edited} />
      </aside>

      <main className="center">
        <MapView
          ref={map}
          basemap={basemap}
          theme={theme}
          invLayer={invLayer}
          showBuildings={showBuildings}
          showExisting={showExisting}
          showRegionPv={showRegionPv}
          showPanels={showPanels}
          showFlagged={showFlagged}
          flaggedVersion={detSum ? String(detSum.counts.n_flagged) : ""}
          panelsVersion={panelsVersion}
          showRegion={showRegion}
          colorMode={colorMode}
          aoiId={ready || phase === "acquiring" ? aoi?.id ?? null : null}
          tilesVersion={tilesVersion}
          selectedBuildingId={selectedId}
          regionGeoJson={region}
          detections={detections}
          scene={scene}
          sun={sun}
          cloudPct={cloudPct}
          highlightIds={hl}
          onPolygon={onPolygon}
          onSelectBuilding={select}
        />
        <div className="restore">
          {!leftOpen && <button className="chipbtn" onClick={() => setLeftOpen(true)}>☰ Analysis</button>}
          {cards && !panelOpen && <button className="chipbtn" onClick={() => setPanelOpen(true)}>▦ Summary</button>}
          {stats && !dockShown && <button className="chipbtn" onClick={() => setDockShown(true)}>▤ Results</button>}
        </div>
        <div className={`layerctl ${layersOpen ? "open" : ""}`}>
          <button className="layerbtn" onClick={() => setLayersOpen((o) => !o)} aria-expanded={layersOpen} aria-label="Map layers" title="Map layers">
            <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="currentColor" d="M12 3 2 8.5l10 5.5 10-5.5zm-7.6 9.3L2 13.6l10 5.5 10-5.5-2.4-1.3L12 16.5z"/></svg>
            <span>Layers</span>
          </button>
          {layersOpen && (
            <div className="layerpop">
              <div className="seg" role="group" aria-label="Basemap">
                <button className={basemap === "osm" ? "on" : ""} onClick={() => setBasemap("osm")}>{theme === "dark" ? "Dark" : "Streets"}</button>
                <button className={basemap === "satellite" ? "on" : ""} onClick={() => setBasemap("satellite")}>Satellite</button>
              </div>
              <label><input type="checkbox" checked={showRegion} onChange={(e) => setShowRegion(e.target.checked)} /> Region boundary</label>
              <label className={aoi ? "" : "disabled"}><input type="checkbox" checked={showBuildings} onChange={(e) => setShowBuildings(e.target.checked)} disabled={!aoi} /> Buildings</label>
              <label className={detections ? "" : "disabled"} title={detections ? "Human-traced in OpenStreetMap" : "Run “Existing PV” first"}>
                <input type="checkbox" checked={showExisting} onChange={(e) => setShowExisting(e.target.checked)} disabled={!detections} /> Existing PV
              </label>
              <label className={detSum ? "" : "disabled"} title={detSum ? "Sentinel-2 classifier: magenta = not in OSM, green = also mapped. Unverified." : "Not scored for this area"}>
                <input type="checkbox" checked={showFlagged} disabled={!detSum} onChange={(e) => setShowFlagged(e.target.checked)} /> AI-flagged roofs
              </label>
              <label className={optSummary ? "" : "disabled"} title={optSummary ? undefined : "Run the optimizer first"}>
                <input type="checkbox" checked={showPanels} disabled={!optSummary} onChange={(e) => setShowPanels(e.target.checked)} /> Optimized panels
              </label>
              <div className="sub">PV inventory{!aoi && <span className="muted"> · draw an area first</span>}</div>
              <div className="seg" role="group" aria-label="Inventory layer">
                {([["none", "Off"], ["density", "Density"], ["hotspots", "Hot spots"], ["grid", "Grid"]] as [InvLayer, string][]).map(([k, l]) => (
                  <button key={k} className={invLayer === k ? "on" : ""} disabled={!aoi && k !== "none"} onClick={() => setInvLayer(k)}>{l}</button>
                ))}
              </div>
              <div className="sub">Colour by</div>
              <div className="seg three" role="group" aria-label="Building colour">
                <button className={colorMode === "size" ? "on" : ""} onClick={() => setColorMode("size")}>Size</button>
                <button className={colorMode === "suitability" ? "on" : ""} onClick={() => setColorMode("suitability")}>Suitability</button>
                <button className={colorMode === "potential" ? "on" : ""} onClick={() => setColorMode("potential")}>Potential</button>
              </div>
            </div>
          )}
        </div>
        {legendOpen ? (
          <div className="legend-wrap">
            <button className="legend-x" onClick={() => setLegendOpen(false)} aria-label="Hide legend" title="Hide legend">×</button>
            <Legend mode={colorMode} showExisting={showExisting && !!detections} showRegionPv={showRegionPv} showPanels={showPanels && !!optSummary} hasRoofAnalysis={!!roofs}
              inventory={invLayer !== "none" && aoi ? invRamps?.[invLayer] ?? null : null} />
          </div>
        ) : (
          <button className="legend-show" onClick={() => setLegendOpen(true)} aria-label="Show legend" title="Show legend">
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path fill="currentColor" d="M4 5h3v3H4zm5 0h11v3H9zm-5 6h3v3H4zm5 0h11v3H9zm-5 6h3v3H4zm5 0h11v3H9z"/></svg>
            Legend
          </button>
        )}
        {drawer === "answers" && (
          <AnswersPanel
            answers={answers} scope={scope} canUseAoi={phase === "ready"} loading={answersBusy} error={answersError} showRegionPv={showRegionPv}
            onScope={setScope} onToggleRegionPv={setShowRegionPv} onFly={(lon, lat) => map.current?.flyToBounds([lon - 0.012, lat - 0.012, lon + 0.012, lat + 0.012])}
            onClose={() => setDrawer(null)}
          />
        )}
        {drawer === "inventory" && <InventoryPanel layer={invLayer} onLayer={setInvLayer} onClose={() => setDrawer(null)} />}
        {drawer === "planner" && (
          <PlannerPanel
            aoiId={aoi?.id ?? null} ready={ready} hasResource={!!resource} tilt={optTilt} az={optAz}
            onHighlight={setHl} onFly={(lon, lat) => map.current?.flyToBounds([lon - 0.0015, lat - 0.0015, lon + 0.0015, lat + 0.0015])} onClose={() => setDrawer(null)}
          />
        )}
        {sunOpen && (
          <SunPanel
            lat={resource?.lat ?? 33.68} lon={resource?.lon ?? 73.0} tilt={optTilt} az={optAz} cycles={cycles} forecast={forecast} forecastError={forecastErr}
            onSun={(s, c) => { setSun(s); setCloudPct(c); }} onClose={() => setSunOpen(false)}
          />
        )}
        {building && <BuildingPanel b={building} onClose={() => select(null)} />}
        {busy && (
          <div className="busy" role="status" aria-live="polite">
            <span className="spin" />
            {stepJob?.job.message ?? "Working…"}
          </div>
        )}
      </main>

      <aside className={`right ${panelOpen ? "" : "collapsed"}`}>
        <button className="panel-x" onClick={() => setPanelOpen(false)} aria-label="Close summary panel" title="Close panel">×</button>
        {panelOpen && (
          <>
            <h3 className="pad sumhead">Summary
              <span className="exports">
                {(["csv", "geojson", "gpkg"] as const).map((k) => (
                  <a key={k} className={`btnlink ${ready ? "" : "disabled"}`} href={ready && aoi ? `/api/export/${aoi.id}/${k}` : undefined} download aria-disabled={!ready} title={`Download ${k.toUpperCase()} (stored results, with licence notice)`}>{k === "geojson" ? "JSON" : k.toUpperCase()}</a>
                ))}
              </span>
            </h3>
            <KpiPanel cards={cards} />
          </>
        )}
      </aside>

      <footer className="bottom">
        <button className="dockbtn dockx" onClick={() => setDockShown(false)} aria-label="Close results" title="Close">×</button>
        <button className="dockbtn" onClick={() => setDockOpen((o) => !o)} aria-label={dockOpen ? "Collapse results" : "Expand results"} title={dockOpen ? "Collapse" : "Expand"}>{dockOpen ? "▾" : "▴"}</button>
        <ResultsTabs stats={stats} resource={resource} existing={existing} roofs={roofs} opt={optSummary} cycles={cycles} detection={detSum} />
      </footer>
    </div>
  );
}
