import { useState } from "react";
import { ExistingVsPotential, MonthlyGhi, ObjectivesChart, MonthlyYield, OrientationGrid, SizeChart, SuitabilityChart } from "../charts/Charts";
import { CloudChart, CyclesChart } from "./SunPanel";
import Info from "./Info";
import type { DetectionSummary, Cycles, BuildingStats, ExistingResult, OptResult, OptSummary, ResourceInfo, RoofResult } from "../types/api";

type Tab = "buildings" | "cycles" | "detect" | "resource" | "compare" | "optimize" | "method";

interface Props {
  stats: BuildingStats | null;
  resource: ResourceInfo | null;
  existing: ExistingResult | null;
  roofs: RoofResult | null;
  opt: OptSummary | null;
  cycles: Cycles | null;
  detection: DetectionSummary | null;
}

const f = (v: number, d = 0) => v.toLocaleString("en-US", { maximumFractionDigits: d });

export default function ResultsTabs({ stats, resource, existing, roofs, opt, cycles, detection }: Props) {
  const [tab, setTab] = useState<Tab>("buildings");
  const tabs: [Tab, string][] = [["buildings", "Buildings"], ["resource", "Solar resource"], ["cycles", "Daily and seasonal cycles"], ["compare", "Existing vs potential"], ["optimize", "Optimized layout"], ["detect", "AI detection"], ["method", "Method and assumptions"]];
  return (
    <div className="results">
      <div className="tabs" role="tablist">
        {tabs.map(([k, l]) => (
          <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>
        ))}
      </div>
      <div className="tabbody">
        {tab === "buildings" &&
          (stats ? (
            <div className="grid3">
              <SizeChart stats={stats} />
              <div className="small">
                <h4>Footprints<Info>Sources: VIDA Open Buildings (Google + Microsoft) and OSM gap-fill. Footprints are model-derived from imagery, not a cadastral survey.</Info></h4>
                <p>{f(stats.n_buildings)} buildings · {f(stats.buildings_per_km2)} per km² · footprints cover {(stats.footprint_coverage_fraction * 100).toFixed(1)}% of the area</p>
                <p>Median {f(stats.median_footprint_area_m2)} m² · mean {f(stats.mean_footprint_area_m2)} m² · total {f(stats.total_footprint_area_m2)} m²</p>
                <p className="muted">{Object.entries(stats.by_source).map(([k, v]) => `${k.replace("vida_", "VIDA ")} ${f(v)}`).join(" · ")}</p>
              </div>
              {roofs ? <SuitabilityChart roofs={roofs} /> : <p className="empty">Run rooftop screening for suitability</p>}
            </div>
          ) : (
            <p className="empty">Draw an area to begin</p>
          ))}

        {tab === "resource" &&
          (resource ? (
            <div className="grid3">
              <MonthlyYield res={resource} />
              <MonthlyGhi res={resource} />
              <div className="small">
                <h4>Solar resource at the area</h4>
                <table className="kv">
                  <tbody>
                    <tr><th>GHI</th><td>{f(resource.annual.ghi_kwh_m2_year)} kWh/m²/yr</td></tr>
                    <tr><th>DNI / DHI</th><td>{f(resource.annual.dni_kwh_m2_year)} / {f(resource.annual.dhi_kwh_m2_year)} kWh/m²/yr</td></tr>
                    <tr><th>Year-to-year GHI variation</th><td>{resource.annual.ghi_interannual_cv_percent.toFixed(1)}% (std/mean, 2005–2023)</td></tr>
                    <tr><th>Mean air temp / wind</th><td>{resource.annual.temp_air_mean_c.toFixed(1)} °C / {resource.annual.wind_speed_mean_ms.toFixed(1)} m/s</td></tr>
                    <tr><th>Reference system ({resource.annual.reference_system.tilt_deg}° / {resource.annual.reference_system.azimuth_deg}°)</th><td>{f(resource.annual.reference_system.specific_yield_kwh_kwp_ac)} kWh/kWp AC · PR {resource.annual.reference_system.performance_ratio.toFixed(2)} · CF {(resource.annual.reference_system.capacity_factor_dc * 100).toFixed(1)}%</td></tr>
                    <tr><th>Yield, yearly 5–95%</th><td>{f(resource.annual.reference_system.yield_p05_p95_across_years[0])}–{f(resource.annual.reference_system.yield_p05_p95_across_years[1])} kWh/yr (observed years)</td></tr>
                    {resource.annual.nasa_ghi_difference_percent != null && <tr><th>NASA POWER GHI vs PVGIS</th><td>{resource.annual.nasa_ghi_difference_percent > 0 ? "+" : ""}{resource.annual.nasa_ghi_difference_percent.toFixed(1)}% (independent cross-check)</td></tr>}
                  </tbody>
                </table>
                <p className="muted">{resource.dataset}; point {resource.lat.toFixed(2)}°N {resource.lon.toFixed(2)}°E, {resource.elevation_m} m. Reference period {resource.period_start.slice(0, 4)}–{resource.period_end.slice(0, 4)}, not today’s weather.</p>
              </div>
              <OrientationGrid cells={resource.annual.specific_yield_table} chosen={roofs ? { tilt: roofs.orientation.tilt_deg, az: roofs.orientation.azimuth_deg } : undefined} />
            </div>
          ) : (
            <p className="empty">Run “Solar resource” first</p>
          ))}

        {tab === "cycles" && (
          cycles ? (
            <div className="grid3">
              <CyclesChart cycles={cycles} />
              <CloudChart cycles={cycles} />
              <div className="small">
                <h4>Cloud and weather climatology</h4>
                <p>Daylight hours: {Object.entries(cycles.cloud.annual_share_of_daylight_hours).map(([k, v]) => `${k.replace("_", " ")} ${(v * 100).toFixed(0)}%`).join(", ")}. Share of PV energy: {Object.entries(cycles.cloud.annual_share_of_pv_energy).map(([k, v]) => `${k.replace("_", " ")} ${(v * 100).toFixed(0)}%`).join(", ")}.</p>
                <p>Mean clear-sky index {cycles.cloud.mean_kt}. {cycles.cloud.definition}.</p>
                <p className="muted">{cycles.label}. Local time UTC+5. System {cycles.system.tilt_deg}° / {cycles.system.azimuth_deg}°.</p>
              </div>
            </div>
          ) : <p className="empty">Run “Solar resource” first</p>
        )}

        {tab === "detect" && (
          detection ? (
            <div className="grid3">
              <div className="small">
                <h4>In this area<Info>{detection.caveat} Imagery: Sentinel-2 L2A, {detection.validation.imagery.n_scenes} scenes {detection.validation.imagery.date_range}, per-pixel median at 10 m.</Info></h4>
                <p><b>{f(detection.counts.n_flagged)}</b> of {f(detection.counts.n_scored)} scored buildings are flagged as PV-like; <b>{f(detection.counts.n_flagged_unmapped)}</b> of them have no PV mapped in OSM (candidates to check, not confirmed).</p>
              </div>
              <div className="small">
                <h4>Validation<Info>Spatial cross-validation in 1 km blocks. Unlabelled buildings may carry unmapped PV, so these figures understate true skill and cannot give precision.</Info></h4>
                <table className="kv"><tbody>
                  <tr><th>ROC-AUC, spectra + size</th><td>{detection.validation.roc_auc.toFixed(3)}</td></tr>
                  <tr><th>ROC-AUC, roof size only</th><td>{detection.validation.baseline_area_only_roc_auc.toFixed(3)}</td></tr>
                  <tr><th>PR-AUC (random = {detection.validation.pr_auc_if_random.toFixed(2)})</th><td>{detection.validation.pr_auc.toFixed(3)}</td></tr>
                  <tr><th>Labelled positives</th><td>{f(detection.validation.n_positive_osm_mapped)} of {f(detection.validation.n_with_pixels)} ({(detection.validation.positive_rate * 100).toFixed(1)}%)</td></tr>
                </tbody></table>
              </div>
              <div className="small">
                <h4>By roof size<Info>Recall at a threshold that flags as many buildings as OSM maps. Small roofs are near the limit of 10 m pixels.</Info></h4>
                <table className="kv"><thead><tr><th>Size</th><th>n</th><th>AUC</th><th>Recall</th><th>Flag rate, unmapped</th></tr></thead><tbody>
                  {detection.validation.by_size.map((r) => <tr key={r.class}><td>{r.class}</td><td>{f(r.n)}</td><td>{r.roc_auc !== null ? r.roc_auc.toFixed(2) : "—"}</td><td>{r.recall_at_threshold !== undefined ? (r.recall_at_threshold * 100).toFixed(0) + "%" : "—"}</td><td>{r.flag_rate_among_unlabelled !== undefined ? (r.flag_rate_among_unlabelled * 100).toFixed(1) + "%" : "—"}</td></tr>)}
                </tbody></table>
              </div>
            </div>
          ) : <p className="empty">Not scored for this area<Info>The classifier is trained on the analysed part of Islamabad.</Info></p>
        )}

        {tab === "compare" && (
          <div className="grid3">
            <ExistingVsPotential existing={existing} roofs={roofs} />
            <div className="small">
              <h4>Existing PV (observed presence, estimated capacity)</h4>
              {existing ? (
                <ul className="tight">
                  <li><b>{f(existing.n_mapped_installations)}</b> hand-mapped installations in the area, {f(existing.mapped_outline_area_m2)} m² of outlines (median {f(existing.median_installation_area_m2 ?? 0)} m²).</li>
                  <li>Capacity {f(existing.capacity_kwp_dc_q05_q50_q95[1] / 1000, 2)} MWp ({f(existing.capacity_kwp_dc_q05_q50_q95[0] / 1000, 2)}–{f(existing.capacity_kwp_dc_q05_q50_q95[2] / 1000, 2)}).</li>
                  <li className="muted">{existing.caveat}</li>
                </ul>
              ) : <p className="empty">Not run yet</p>}
            </div>
            <div className="small">
              <h4>Rooftop potential (screening estimate)</h4>
              {roofs ? (
                <ul className="tight">
                  <li>{f(roofs.n_buildings)} roofs; {f(roofs.n_by_suitability.suitable)} suitable, {f(roofs.n_by_suitability.marginal)} marginal. {f(roofs.n_buildings_with_mapped_pv)} already carry mapped PV.</li>
                  <li>Usable roof {f(roofs.estimated_usable_area_m2)} m² → {f(roofs.aggregate_capacity_kwp_q05_q50_q95[1] / 1000, 1)} MWp ({f(roofs.aggregate_capacity_kwp_q05_q50_q95[0] / 1000, 1)}–{f(roofs.aggregate_capacity_kwp_q05_q50_q95[2] / 1000, 1)}).</li>
                  <li className="muted">{roofs.label} Potential is not additional capacity: it overlaps existing PV only where roofs have no mapped PV, and an optimized layout is a separate step.</li>
                </ul>
              ) : <p className="empty">Not run yet</p>}
            </div>
          </div>
        )}

        {tab === "optimize" && (
          opt ? (
            <div className="grid3">
              <ObjectivesChart opt={opt} existing={existing} />
              <div className="small">
                <h4>Latest run: {opt.latest.objective.replace("_", " ")}, {opt.latest.orientation_mode.replace("_", " ")}</h4>
                <table className="kv">
                  <tbody>
                    <tr><th>Roofs analysed</th><td>{f(opt.latest.n_roofs_analysed)} ({f(opt.latest.n_roofs_with_panels)} received panels, {f(opt.latest.n_roofs_with_mapped_pv)} carry mapped PV)</td></tr>
                    <tr><th>Panels</th><td>{f(opt.latest.n_panels)} covering {f(opt.latest.panel_area_m2)} m² (plan view)</td></tr>
                    <tr><th>Capacity</th><td>{f(opt.latest.capacity_kwp_dc / 1000, 2)} MWp DC</td></tr>
                    <tr><th>Generation</th><td>{f(opt.latest.energy_kwh_ac / 1e6, 1)} GWh/yr AC ({f(opt.latest.energy_kwh_ac_q05_q50_q95[0] / 1e6, 1)}–{f(opt.latest.energy_kwh_ac_q05_q50_q95[2] / 1e6, 1)})</td></tr>
                    <tr><th>Specific yield</th><td>{opt.latest.specific_yield_kwh_kwp ? f(opt.latest.specific_yield_kwh_kwp) : "—"} kWh/kWp</td></tr>
                    <tr><th>Orientations</th><td>{Object.entries(opt.latest.panels_by_orientation).map(([k, v]) => `${k}: ${f(v)}`).join("; ") || "—"}</td></tr>
                  </tbody>
                </table>
                <p className="muted">Interval covers the weather year and model structure only; the panel count itself is exact for the stated geometry.</p>
              </div>
              <div className="small">
                <h4>Solver and limits</h4>
                <p>Per-roof solver status: {Object.entries(opt.latest.solver_status_counts).map(([k, v]) => `${k.toLowerCase().replace("_", " ")} ${f(v)}`).join(", ")}. “Optimal” is proven over the generated candidate placements; “feasible” stopped at the time limit.</p>
                <p className="muted">{opt.latest.limits}</p>
                {(["max_capacity", "max_energy"] as const).map((k) => {
                  const r: OptResult | null = opt[k];
                  return r ? <p key={k}><b>{k === "max_capacity" ? "Max capacity" : "Max energy"}:</b> {f(r.n_panels)} panels · {f(r.capacity_kwp_dc / 1000, 2)} MWp · {f(r.energy_kwh_ac / 1e6, 1)} GWh/yr · {r.specific_yield_kwh_kwp ? f(r.specific_yield_kwh_kwp) : "—"} kWh/kWp</p> : <p key={k} className="muted">{k === "max_capacity" ? "Max capacity" : "Max energy"}: not run yet. Run it to compare the objectives.</p>;
                })}
              </div>
            </div>
          ) : (
            <p className="muted">Analysis not available — processing required. Run “Solar optimization”.</p>
          )
        )}

        {tab === "method" && (
          <div className="grid2 small">
            <div>
              <h4>What is observed, estimated, or not available</h4>
              <ul className="tight">
                <li><b>Observed</b>: a person traced an installation in OpenStreetMap; building footprints exist in VIDA (themselves model-derived from imagery).</li>
                <li><b>Estimated</b>: capacity from outline area × 0.18 kWp/m² (EarthPV constant; not validated for Islamabad), roof usable area, rooftop capacity, and every generation figure.</li>
                <li><b>Not available</b>: AI detection of unmapped PV, building-level PV probability, optimized panel layouts. These show “Analysis not available — processing required.”</li>
                <li>Unmapped is not “no PV”. Existing totals are a floor.</li>
              </ul>
              <h4>Energy model</h4>
              <p>PVGIS-ERA5 hourly series → pvlib Perez transposition, physical angle-of-incidence loss, SAPM cell temperature, PVWatts DC with a stated loss budget, then inverter. Output is AC. Compared with PVGIS’s own PV power on identical inputs, annual yield differs by +1.9% to +4.9% depending on orientation (our chain is higher).</p>
            </div>
            <div>
              <h4>Uncertainty</h4>
              <p>Monte Carlo on the GPU ({roofs?.mc_device ?? existing?.mc_device ?? "CUDA if available, else CPU"}): shared area-wide terms (obstacle share, layout efficiency, one of 19 observed ERA5 years, a model-structure factor) plus per-roof variation. Intervals are the 5th–95th percentile under these stated assumptions, not measured error.</p>
              {roofs && (
                <>
                  <h4>Parameters used for rooftop screening</h4>
                  <pre className="params-json">{JSON.stringify({ ...roofs.params, mc: undefined, orientation_for_yield: roofs.orientation, specific_yield_kwh_per_kwp: Math.round(roofs.specific_yield_kwh_kwp) }, null, 1)}</pre>
                </>
              )}
              <p className="muted">Data: © VIDA / Google / Microsoft (ODbL), © OpenStreetMap contributors (ODbL), PVGIS © European Union, geoBoundaries, NASA POWER.</p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
