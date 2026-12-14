import { useEffect, useMemo, useState } from "react";
import Info from "./Info";

/* eslint-disable @typescript-eslint/no-explicit-any */
type J = any;
type Tab = "overview" | "temporal" | "orientation" | "models" | "additions" | "scenarios" | "reference" | "methods";
export type InvLayer = "none" | "density" | "hotspots" | "grid";

const f = (v: number | null | undefined, d = 0) => (v == null || !Number.isFinite(v) ? "—" : v.toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d }));
const pct = (v: number | null | undefined, d = 0) => (v == null ? "—" : `${f(v * 100, d)}%`);
const get = (u: string) => fetch(u).then((r) => (r.ok ? r.json() : Promise.reject(new Error(`${r.status}`))));
const NA = ({ what }: { what: string }) => <p className="empty">{what} not computed yet</p>;

function Line({ xs, series, h = 150, unit = "", marks = [] }: { xs: string[]; series: { name: string; ys: number[]; color: string; dash?: boolean }[]; h?: number; unit?: string; marks?: { at: string; label: string }[] }) {
  const W = 560, P = { l: 40, r: 8, t: 10, b: 22 };
  const max = Math.max(1e-9, ...series.flatMap((s) => s.ys.filter(Number.isFinite)));
  const x = (i: number) => P.l + (i / Math.max(xs.length - 1, 1)) * (W - P.l - P.r);
  const y = (v: number) => P.t + (1 - v / max) * (h - P.t - P.b);
  return (
    <svg viewBox={`0 0 ${W} ${h}`} className="chart wide" role="img" aria-label={series.map((s) => s.name).join(", ")}>
      {[0, 0.5, 1].map((g) => <g key={g}><line className="grid" x1={P.l} x2={W - P.r} y1={y(max * g)} y2={y(max * g)} /><text className="chart-lbl" x={P.l - 4} y={y(max * g) + 3} textAnchor="end">{f(max * g, max * g < 10 ? 1 : 0)}</text></g>)}
      {xs.map((q, i) => (q.endsWith("Q1") ? <text key={q} className="chart-lbl" x={x(i)} y={h - 6} textAnchor="middle">{q.slice(0, 4)}</text> : null))}
      {marks.map((m) => { const i = xs.indexOf(m.at); return i < 0 ? null : <g key={m.at}><line x1={x(i)} x2={x(i)} y1={P.t} y2={h - P.b} stroke="var(--bad)" strokeDasharray="3 3" /><text className="chart-lbl" x={x(i) - 4} y={h - P.b - 6} textAnchor="end">{m.label}</text></g>; })}
      {series.map((s) => (
        <polyline key={s.name} fill="none" stroke={s.color} strokeWidth={2} strokeDasharray={s.dash ? "4 3" : undefined}
          points={s.ys.map((v, i) => (Number.isFinite(v) ? `${x(i)},${y(v)}` : "")).filter(Boolean).join(" ")} />
      ))}
      <text className="chart-lbl" x={W - P.r} y={P.t + 2} textAnchor="end">{unit}</text>
    </svg>
  );
}

function Rose({ hist, from = 90, step = 15 }: { hist: number[]; from?: number; step?: number }) {
  const R = 70, c = 80, max = Math.max(1, ...hist);
  const wedge = (a0: number, a1: number, r: number) => {
    const p = (a: number, rr: number) => [c + rr * Math.sin((a * Math.PI) / 180), c - rr * Math.cos((a * Math.PI) / 180)];
    const [x0, y0] = p(a0, r), [x1, y1] = p(a1, r);
    return `M${c},${c} L${x0},${y0} A${r},${r} 0 0 1 ${x1},${y1} Z`;
  };
  return (
    <svg viewBox="0 0 160 160" className="rose" role="img" aria-label="Azimuth rose">
      {[1 / 3, 2 / 3, 1].map((k) => <circle key={k} cx={c} cy={c} r={R * k} fill="none" stroke="var(--line)" />)}
      {hist.map((n, i) => <path key={i} d={wedge(from + i * step, from + (i + 1) * step, (R * n) / max)} fill="var(--solar)" opacity={0.85} />)}
      {[["N", 0], ["E", 90], ["S", 180], ["W", 270]].map(([t, a]) => <text key={t as string} className="chart-lbl" x={c + 77 * Math.sin(((a as number) * Math.PI) / 180)} y={c - 75 * Math.cos(((a as number) * Math.PI) / 180) + 3} textAnchor="middle">{t}</text>)}
    </svg>
  );
}

function Kpi({ label, value, sub, info }: { label: string; value: string; sub?: string; info?: string }) {
  return (
    <div className="kpi computed">
      <div className="kpi-label"><span>{label}</span></div>
      <div className="kpi-value">{value}{info && <Info side="left">{info}</Info>}</div>
      {sub && <div className="kpi-note">{sub}</div>}
    </div>
  );
}

export default function InventoryPanel({ layer, onLayer, onClose }: { layer: InvLayer; onLayer(l: InvLayer): void; onClose(): void }) {
  const [tab, setTab] = useState<Tab>("overview");
  const [d, setD] = useState<Record<string, J>>({});
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    Promise.all(["overview", "models", "temporal", "orientation", "additions", "methods"].map((k) => get(`/api/inventory/${k}`).then((v) => [k, v] as const)))
      .then((rows) => setD(Object.fromEntries(rows)))
      .catch((e) => setErr(String(e)));
  }, []);
  const o = d.overview, m = d.models, t = d.temporal, or = d.orientation, ad = d.additions;

  return (
    <section className="drawer inventory" aria-label="Solar PV inventory">
      <header className="drawer-head">
        <h3>PV inventory · Islamabad<Info side="down">Implementation of the thesis proposal (S. Saghir): Sentinel-1/2 detection, capacity with uncertainty, installation dating 2018–2025, glint-based orientation and spatial analysis, for the Islamabad core (~232 km²). Public views are aggregated.</Info></h3>
        <button onClick={onClose} aria-label="Close" className="x">×</button>
      </header>
      <div className="seg tabseg" role="tablist">
        {(["overview", "temporal", "orientation", "models", "additions", "scenarios", "reference", "methods"] as Tab[]).map((k) => (
          <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{k[0].toUpperCase() + k.slice(1)}</button>
        ))}
      </div>
      {err && <p className="error">{err}</p>}
      {!o && !err && <p className="empty"><span className="spin" /> Loading</p>}

      {o && tab === "overview" && (
        <div className="acards">
          <div className="kpi-grid three">
            <Kpi label="Installed capacity (2025 Q4)" value={o.capacity?.mwp_point ? `${f(o.capacity.mwp_point)} MWp` : "—"} sub={o.capacity?.mwp_ci90 ? `90% CI ${f(o.capacity.mwp_ci90[0])}–${f(o.capacity.mwp_ci90[1])}` : undefined}
              info="P = Σ pᵢ·Aᵢ·cᵢ·ρ / r. Calibrated probability × footprint × panel-covered share × 0.18 kWp/m², divided by the estimator's area recall measured in well-mapped blocks. Block bootstrap." />
            <Kpi label="Expected PV buildings" value={f(o.capacity?.expected_pv_buildings)} sub={`${f(o.labels?.n_buildings)} buildings scanned`} />
            <Kpi label="OSM-mapped floor" value={`${f(o.capacity?.osm_mapped_floor_mwp)} MWp`} sub={o.capacity?.ratio_estimate_to_osm_floor ? `estimate ×${f(o.capacity.ratio_estimate_to_osm_floor, 1)}` : undefined} info="Hand-traced OSM outlines × 0.18 kWp/m²: a floor, not a census." />
          </div>
          <article className="acard">
            <h4>Map layers</h4>
            <div className="seg" role="group" aria-label="Inventory map layer">
              {([["none", "Off"], ["density", "Capacity density"], ["hotspots", "Hot spots (Gi*)"], ["grid", "Grid stress"]] as [InvLayer, string][]).map(([k, l]) => (
                <button key={k} className={layer === k ? "on" : ""} onClick={() => onLayer(k)}>{l}</button>
              ))}
            </div>
            <p className="note">Surfaces are continuous and drawn only inside your drawn area.</p>
            {o.moran && <p className="small">Clustering: Moran's I <b>{f(o.moran.I, 2)}</b> (permutation p = {f(o.moran.p_perm, 3)})<Info>Queen contiguity on 500 m cells, 999 permutations. Gi* classes at 90/95/99%; FDR-checked.</Info></p>}
          </article>
          {o.capacity?.by_group_mwp_point && (
            <article className="acard">
              <h4>By building density</h4>
              <div className="hbars">
                {Object.entries(o.capacity.by_group_mwp_point as Record<string, number>).map(([k, v]) => (
                  <div className="hrow" key={k}><span className="hl">{k}</span><span className="hbar"><i style={{ width: `${(100 * v) / Math.max(...Object.values(o.capacity.by_group_mwp_point as Record<string, number>))}%`, background: "var(--solar)" }} /></span><span className="hv">{f(v)} MWp</span></div>
                ))}
              </div>
            </article>
          )}
        </div>
      )}

      {o && tab === "temporal" && <Temporal t={t} />}
      {o && tab === "orientation" && <Orientation or={or} />}
      {o && tab === "models" && <Models m={m} />}
      {o && tab === "additions" && <Additions ad={ad} />}
      {o && tab === "scenarios" && <Scenarios sc={ad?.scenario} soil={ad?.soiling} />}
      {o && tab === "reference" && <ReferenceCheck />}
      {o && tab === "methods" && d.methods && (
        <div className="acards">
          <article className="acard"><h4>Sources</h4><table className="kv"><tbody>{d.methods.sources.map((s: J) => <tr key={s.name}><th>{s.name}</th><td className="small">{s.via} · {s.licence}</td></tr>)}</tbody></table></article>
          <article className="acard"><h4>Limitations</h4><ul className="tight small">{d.methods.limitations.map((l: string) => <li key={l}>{l}</li>)}</ul></article>
          <article className="acard"><h4>Downloads</h4><div className="btnrow"><a className="btnlink" href="/api/inventory/grid.geojson" download="islamabad_pv_grid500.geojson">Grid (GeoJSON)</a><a className="btnlink" href="/api/inventory/overview" download="inventory_overview.json">Summary (JSON)</a></div></article>
        </div>
      )}
    </section>
  );
}

function Annual({ a }: { a: J }) {
  if (!a?.years) return null;
  const ys = a.years as string[];
  const v = a.validation;
  return (
    <article className="acard">
      <h4>Annual dating from TESSERA embeddings<Info>One detector trained on 2025 labels, applied to each year's TESSERA embedding (2018–2025). A building is dated to its first year of persistent detection; capacity of buildings never persistently detected stays undated.</Info></h4>
      <Line xs={ys.map((y) => `${y}Q1`)} unit="MWp (dated buildings)" series={[{ name: "Cumulative", ys: ys.map((y) => a.cumulative_mwp_by_year[y]), color: "var(--solar)" }]} />
      <div className="minibars" style={{ gridTemplateColumns: `repeat(${ys.length}, 1fr)` }}>{ys.map((y) => { const n = a.first_year_counts[y] ?? 0, mx = Math.max(...Object.values(a.first_year_counts as Record<string, number>)); return <div key={y} title={`${f(n)} buildings first detected in ${y}`}><i style={{ height: `${(100 * n) / mx}%` }} /><span>{y.slice(2)}</span></div>; })}</div>
      {v && <div className="kpi-grid three"><Kpi label="Exact year" value={pct(v.exact_year_rate)} sub={`${v.n_dated} of ${v.n} reference arrays`} /><Kpi label="Within 1 year" value={pct(v.within_1yr_rate)} /><Kpi label="Interval overlap" value={pct(v.overlap_rate)} sub={`mean bias ${f(v.mean_year_error, 1)} yr`} /></div>}
    </article>
  );
}

function Hybrid({ h }: { h: J }) {
  const g = h?.growth;
  const [qi, setQi] = useState(g ? g.quarters.indexOf("2025Q4") : 0);
  if (!g) return null;
  const v = h.validation;
  return (
    <article className="acard">
      <h4>Quarterly installations (hybrid dating)<span className="pill suitable">validated</span><Info>{h.method}. Interval = changepoint quarter ±1. 2025 quarters are also shown corrected for the last TESSERA year's measured completeness. Later quarters are right-censored.</Info></h4>
      <Line xs={g.quarters} unit="MWp / quarter" series={[{ name: "New per quarter", ys: g.new_mwp.map((v: number, k: number) => (k === 0 ? NaN : v)), color: "var(--solar)" }, ...(g.new_mwp_corrected ? [{ name: "2025 completeness-corrected", ys: g.new_mwp_corrected.map((v: number, k: number) => (k === 0 ? NaN : v)), color: "#ff8f1f", dash: true }] : [])]} marks={[{ at: "2025Q1", label: "Buyback cut" }]} />
      <p className="note">Present before 2018: {f(g.new_mwp[0], 1)} MWp (not shown as a 2018 installation). Dashed: 2025 corrected for completeness; quarters after 2025 are right-censored.</p>
      <label className="field slider"><span>{g.quarters[qi]}</span><input type="range" min={0} max={g.quarters.length - 1} value={qi} onChange={(e) => setQi(+e.target.value)} /></label>
      <div className="big">{f(g.cumulative_mwp[qi], 1)} <small>MWp dated by end of {g.quarters[qi]}</small></div>
      {v && <div className="kpi-grid three"><Kpi label="Interval overlap" value={pct(v.overlap_rate)} sub={`${v.n_dated} of ${v.n} reference arrays`} /><Kpi label="High-confidence overlap" value={pct(v.high_conf_overlap)} /><Kpi label="Median end lag" value={`${f(v.median_end_lag_days)} d`} /></div>}
    </article>
  );
}

function Temporal({ t }: { t: J }) {
  const g = t?.dating?.growth;
  const [qi, setQi] = useState(g ? g.quarters.length - 1 : 0);
  if (!g) return <div className="acards"><Annual a={t?.tessera_annual} /><Hybrid h={t?.hybrid} /><p className="note">S2 quarters available: {t?.s2_quarters_available?.length ?? 0} / 32</p></div>;
  const v = t.dating.validation;
  return (
    <div className="acards">
      <Annual a={t.tessera_annual} />
      <Hybrid h={t.hybrid} />
      <article className="acard">
        <h4>Quarterly dating (spectral composites)<span className="pill unsuitable">failed validation</span><Info>Each dated building's capacity is spread uniformly over its interval (last confident absence → first persistent presence). Undated capacity: {f(g.undated_capacity_mwp)} MWp.</Info></h4>
        <Line xs={g.quarters} unit="MWp" series={[{ name: "Cumulative", ys: g.cumulative_mwp, color: "var(--solar)" }, { name: "New per quarter", ys: g.new_mwp, color: "#ff8f1f", dash: true }]} marks={[{ at: "2025Q1", label: "Buyback cut" }]} />
        <label className="field slider"><span>{g.quarters[qi]}</span><input type="range" min={0} max={g.quarters.length - 1} value={qi} onChange={(e) => setQi(+e.target.value)} /></label>
        <div className="big">{f(g.cumulative_mwp[qi], 1)} <small>MWp by end of {g.quarters[qi]}</small></div>
      </article>
      {v && (
        <article className="acard">
          <h4>Quarterly validation against dated imagery<Info>{v.n_reference} arrays interpreted on Esri Wayback captures (last absent / first present). Interval overlap = the estimated and reference intervals intersect.</Info></h4>
          <div className="kpi-grid three">
            <Kpi label="Interval overlap" value={pct(v.overlap_rate)} sub={`${v.n_matched - v.n_undated} dated of ${v.n_matched}`} />
            <Kpi label="Median width" value={v.median_width_days ? `${f(v.median_width_days / 30.4)} mo` : "—"} />
            <Kpi label="Lag vs reference" value={v.median_lag_days_interval_end != null ? `${f(v.median_lag_days_interval_end)} d` : "—"} sub={`first-detection baseline ${f(v.median_lag_days_first_detection_baseline)} d`} />
          </div>
        </article>
      )}
      <p className="note">S2 quarters available: {t.s2_quarters_available?.length ?? 0} / 32</p>
    </div>
  );
}

function Orientation({ or }: { or: J }) {
  const s = or?.simulation;
  const ref = or?.outline_reference;
  return (
    <div className="acards">
      {s?.all ? (
        <article className="acard">
          <h4>Glint method — simulation on real Sentinel-2 geometry<Info>{s.n_scenes_geometry} scenes ({s.date_range}). Specular normals span tilt {f(s.nspec_tilt_range_deg[0])}–{f(s.nspec_tilt_range_deg[1])}°, azimuth {f(s.nspec_az_range_deg[0])}–{f(s.nspec_az_range_deg[1])}°: only arrays facing that window can ever glint at 10:30.</Info></h4>
          <div className="kpi-grid three">
            <Kpi label="Observable orientations" value={pct(s.share_orientations_observable)} sub="of tilt 5–40°, az 90–270°" />
            <Kpi label="Fit rate (observable)" value={pct(s.observable_only.fit_rate)} />
            <Kpi label="Median angular error" value={`${f(s.observable_only.median_angular_error_deg, 1)}°`} sub={`tilt ${f(s.observable_only.median_abs_tilt_error_deg, 1)}° · az ${f(s.observable_only.median_abs_az_error_deg, 1)}°`} />
          </div>
          <div className="hbars">
            {Object.entries(s.by_azimuth as Record<string, J>).map(([k, v]) => (
              <div className="hrow" key={k}><span className="hl">{k}</span><span className="hbar"><i style={{ width: `${100 * (v.fit_rate ?? 0)}%`, background: "var(--solar)" }} /></span><span className="hv">{pct(v.fit_rate)} <em>fit</em></span></div>
            ))}
          </div>
        </article>
      ) : <NA what="Glint simulation" />}
      {or?.applied?.n_arrays && (
        <article className="acard">
          <h4>Estimated on real arrays<Info>{or.applied.note}</Info></h4>
          <div className="rose-row"><Rose hist={or.applied.az_hist_90_270_by15} /><div className="small"><p><b>{f(or.applied.n_glint)}</b> of {f(or.applied.n_arrays)} large arrays show a glint lobe.</p><p>Median tilt {f(or.applied.median_tilt, 0)}°, azimuth {f(or.applied.median_az, 0)}°.</p></div></div>
        </article>
      )}
      {or?.image_validation?.n && (
        <article className="acard">
          <h4>Checked against high-resolution imagery<Info>{or.image_validation.method}</Info></h4>
          <div className="kpi-grid three"><Kpi label="Median azimuth difference" value={`${f(or.image_validation.median_abs_az_diff_deg)}°`} sub={`${or.image_validation.n} large arrays`} /><Kpi label="Within 20°" value={pct(or.image_validation.within_20_deg)} /><Kpi label="Bias (glint − image)" value={`${f(or.image_validation.mean_bias_deg, 0)}°`} /></div>
          <p className="note">Readable share is capped by physics: at the 10:30 overpass only south-east facing panels (≈127–166°) can glint; most panels face due south.</p>
        </article>
      )}
      {ref?.facing_hist_90_270_by15 && (
        <article className="acard">
          <h4>Outline geometry (reference)<Info>{ref.note} The peaks at ~150° and ~240° follow Islamabad's 45°-rotated sector grid: traced outlines align with roofs, not with module facing.</Info></h4>
          <div className="rose-row"><Rose hist={ref.facing_hist_90_270_by15} /><p className="small">{f(ref.n_reliable)} regular arrays ≥ 30 m². Median {f(ref.median_facing_deg)}°.</p></div>
        </article>
      )}
    </div>
  );
}

function Models({ m }: { m: J }) {
  const b = m?.benchmark;
  if (!b?.models) return <NA what="Model benchmark" />;
  const rows = Object.entries(b.models as Record<string, J>).sort((a, c) => c[1].pr_auc - a[1].pr_auc);
  const seg = m.segmentation;
  return (
    <div className="acards">
      <article className="acard">
        <h4>Building-level detection (test blocks)<Info>{b.n_test_labelled} labelled test buildings ({b.n_test_positive} PV) in held-out 1 km blocks. Negatives = presumed negatives from well-mapped blocks. 90% block-bootstrap intervals.</Info></h4>
        <table className="kv ledger"><thead><tr><th>Model</th><th>ROC-AUC</th><th>PR-AUC</th><th>F1</th><th>Recall</th></tr></thead><tbody>
          {rows.map(([k, v]) => (
            <tr key={k} className={k === b.selected ? "sel" : ""}><th>{k}{k === b.selected && <span className="pill marginal">selected</span>}</th><td>{f(v.roc_auc, 3)} <em className="muted">({f(v.roc_auc_ci90[0], 2)}–{f(v.roc_auc_ci90[1], 2)})</em></td><td>{f(v.pr_auc, 3)}</td><td>{f(v.f1, 3)}</td><td>{pct(v.recall)}</td></tr>
          ))}
        </tbody></table>
        <p className="note">Does Sentinel-1 help? LR ΔPR-AUC {f(b.s1_adds_value?.LR?.delta_pr_auc, 3)}, XGB {f(b.s1_adds_value?.XGB?.delta_pr_auc, 3)}<Info>McNemar p: LR {f(b.s1_adds_value?.LR?.mcnemar_p, 4)}, XGB {f(b.s1_adds_value?.XGB?.mcnemar_p, 4)}. TESSERA embeddings already fuse a full year of S1+S2.</Info></p>
      </article>
      {seg?.S2 ? (
        <article className="acard">
          <h4>Large-array segmentation (U-Net, SSL4EO ResNet-50)<Info>{seg.encoder}. Patch {seg.patch_px} px, test blocks only.</Info></h4>
          <table className="kv"><thead><tr><th></th><th>Pixel IoU</th><th>Pixel F1</th><th>Object recall ≥400 m²</th><th>Object precision</th></tr></thead><tbody>
            {(["S2", "S2S1"] as const).map((k) => <tr key={k}><th>{k === "S2" ? "S2" : "S2 + S1"}</th><td>{f(seg[k].pixel_iou, 3)}</td><td>{f(seg[k].pixel_f1, 3)}</td><td>{pct(seg[k].object_recall_ge400m2)}</td><td>{pct(seg[k].object_precision)}</td></tr>)}
          </tbody></table>
        </article>
      ) : <NA what="Segmentation" />}
      {rows[0] && (
        <article className="acard">
          <h4>Recall by roof size — {b.selected}</h4>
          <div className="hbars">{Object.entries((b.models[b.selected].recall_by_size ?? {}) as Record<string, number>).map(([k, v]) => <div className="hrow" key={k}><span className="hl">{k} m²</span><span className="hbar"><i style={{ width: `${100 * v}%`, background: "var(--solar)" }} /></span><span className="hv">{pct(v)}</span></div>)}</div>
        </article>
      )}
    </div>
  );
}

function Additions({ ad }: { ad: J }) {
  if (!ad) return <NA what="Additions" />;
  const s = ad.soiling, te = ad.terrain, gi = ad.grid_impact, po = ad.policy, th = ad.thermal;
  const months = ["J", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"];
  return (
    <div className="acards">
      {s?.monthly_mean_loss_pct && (
        <article className="acard">
          <h4>Soiling and dust<Info>Kimber-type accumulation, {s.assumptions.base_rate_pct_per_day_at_mean_pm10}%/day at mean PM10 ({s.mean_pm10_ugm3} µg/m³, CAMS), reset by rain ≥ {s.assumptions.rain_cleaning_threshold_mm} mm (ERA5).</Info></h4>
          <div className="big">{f(s.mean_loss_pct_2018_2025, 1)}% <small>mean energy loss 2018–2025</small></div>
          <div className="minibars">{months.map((mm, i) => { const v = s.monthly_mean_loss_pct[String(i + 1)]; return <div key={i} title={`${f(v, 1)}%`}><i style={{ height: `${(v / 6) * 100}%` }} /><span>{mm}</span></div>; })}</div>
          <p className="note">Cleaning every 14 days → {f(s.cleaning_scenarios_mean_loss_pct.every_14_days, 1)}% · 30 days → {f(s.cleaning_scenarios_mean_loss_pct.every_30_days, 1)}%</p>
        </article>
      )}
      {gi?.n_cells && (
        <article className="acard">
          <h4>Grid impact<Info>{gi.assumptions.note} Demand proxy {gi.assumptions.daytime_demand_W_per_m2_floor} W/m² floor × {gi.assumptions.floors} floors.</Info></h4>
          <div className="kpi-grid three"><Kpi label="Peak PV injection" value={`${f(gi.total_peak_pv_mw)} MW`} /><Kpi label="Cells PV > demand" value={f(gi.cells_ratio_gt_1)} sub={`of ${f(gi.n_cells)}`} /><Kpi label="Cells PV > ½ demand" value={f(gi.cells_ratio_gt_0_5)} /></div>
        </article>
      )}
      {po?.event && (
        <article className="acard">
          <h4>Policy natural experiment<Info>{po.design}. Caveats: {po.caveats.join(" ")}</Info></h4>
          <p className="small">{po.event.date}: {po.event.what}.</p>
          <p className={`note ${po.robust_slope ? "" : "warn"}`}>{po.verdict}</p>
          <div className="kpi-grid three"><Kpi label="Trend change" value={`${f(po.slope_change_mwp_per_q, 1)} MWp/q²`} sub={po.robust_slope ? "robust" : `p = ${f(po.slope_change_p, 3)}`} /><Kpi label="Level change" value={`${f(po.level_change_mwp, 1)} MWp/q`} sub={po.robust_level ? "robust" : "not robust"} /><Kpi label="Pre-trend" value={`${f(po.pre_trend_mwp_per_q, 1)} MWp/q`} /></div>
        </article>
      )}
      {te?.beam_loss_pct && (
        <article className="acard">
          <h4>Mountainous terrain (Margalla Hills)<Info>{te.dem}; horizon from 36 directions to 5 km, weighted by clear-sky beam irradiance. {te.s1_note}</Info></h4>
          <div className="kpi-grid three"><Kpi label="Cells losing > 5% beam" value={f(te.n_cells_beam_loss_gt5pct)} sub={`of ${f(te.n_cells)}`} /><Kpi label="Max beam loss" value={`${f(te.beam_loss_pct.max)}%`} /><Kpi label="Recall flat / rolling" value={`${pct(te.recall_by_slope["flat <3"]?.recall)} / ${pct(te.recall_by_slope["rolling 3-8"]?.recall)}`} /></div>
        </article>
      )}
      {th?.n_scenes && (
        <article className="acard">
          <h4>Thermal (Landsat 8/9)<Info>{th.resolution_note} {th.ecostress}</Info></h4>
          <p className="small">PV roofs are <b>{f(th.pv_minus_nonpv_anomaly_C, 2)} °C</b> different from non-PV roofs (large roofs {f(th.large_roofs_diff_C, 2)} °C): no usable signal at 100 m.</p>
        </article>
      )}
    </div>
  );
}

function Scenarios({ sc, soil }: { sc: J; soil: J }) {
  const [mult, setMult] = useState(1);
  const [years, setYears] = useState(5);
  const [clean, setClean] = useState(30);
  const proj = useMemo(() => {
    if (!sc?.saturation_mwp_technical) return null;
    const K = sc.saturation_mwp_technical, r = sc.logistic_rate_per_year * mult, base = sc.reference_2025Q4_mwp;
    const t0 = Math.log(K / base - 1) / r;                                         // years until midpoint from end of 2025
    const ys = Array.from({ length: years * 4 + 1 }, (_, i) => K / (1 + Math.exp(-r * (i / 4 - t0))));
    return { xs: Array.from({ length: ys.length }, (_, i) => `${2026 + Math.floor((i + 3) / 4) - (i === 0 ? 1 : 0)}Q${((i + 3) % 4) + 1}`), ys, K };
  }, [sc, mult, years]);
  if (!proj) return <NA what="Scenario parameters" />;
  const end = proj.ys[proj.ys.length - 1];
  const loss = soil?.cleaning_scenarios_mean_loss_pct?.[`every_${clean}_days`] ?? soil?.mean_loss_pct_2018_2025 ?? 0;
  const gwh = (end * sc.specific_yield_kwh_kwp * (1 - loss / 100)) / 1000;
  return (
    <div className="acards">
      <article className="acard">
        <h4>What-if adoption<Info>{sc.note} Fitted rate {f(sc.logistic_rate_per_year, 2)}/yr; saturation = technical rooftop potential {f(sc.saturation_mwp_technical)} MWp.</Info></h4>
        <label className="field slider"><span>Growth × {f(mult, 1)}</span><input type="range" min={0.3} max={2} step={0.1} value={mult} onChange={(e) => setMult(+e.target.value)} /></label>
        <label className="field slider"><span>{years} years ahead</span><input type="range" min={1} max={10} value={years} onChange={(e) => setYears(+e.target.value)} /></label>
        <label className="field"><span>Panel cleaning</span><select value={clean} onChange={(e) => setClean(+e.target.value)}>{[7, 14, 30, 60].map((n) => <option key={n} value={n}>every {n} days</option>)}</select></label>
        <Line xs={proj.xs} unit="MWp" series={[{ name: "Projected", ys: proj.ys, color: "var(--solar)" }]} />
        <div className="kpi-grid three"><Kpi label={`Capacity ${2025 + years}`} value={`${f(end)} MWp`} /><Kpi label="Annual energy" value={`${f(gwh)} GWh`} sub={`soiling −${f(loss, 1)}%`} /><Kpi label="Share of potential" value={pct(end / proj.K)} /></div>
      </article>
    </div>
  );
}


type Mark = "absent" | "present" | "unsure";
function ReferenceCheck() {
  const [tasks, setTasks] = useState<{ id: number; captures: string[] }[] | null>(null);
  const [name, setName] = useState(() => { try { return localStorage.getItem("sgai-interpreter") ?? ""; } catch { return ""; } });
  const [i, setI] = useState(0);
  const [marks, setMarks] = useState<Record<string, Mark>>({});
  const [done, setDone] = useState<Record<number, boolean>>({});
  const [agree, setAgree] = useState<J>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { get("/api/inventory/reference/tasks").then((t) => setTasks(t.tasks)).catch((e) => setErr(String(e))); get("/api/inventory/reference/agreement").then(setAgree).catch(() => undefined); }, []);
  useEffect(() => { setMarks({}); }, [i]);
  if (err) return <p className="error">{err}</p>;
  if (!tasks) return <p className="empty"><span className="spin" /> Loading</p>;
  if (!tasks.length) return <NA what="Reference chips" />;
  const t = tasks[i];
  const ok = name.trim().length >= 2 && t.captures.every((d) => marks[d]);
  const me = agree?.interpreters?.[name.trim().replace(/ /g, "_")];
  async function save() {
    try { localStorage.setItem("sgai-interpreter", name.trim()); } catch { /* ignore */ }
    const r = await fetch("/api/inventory/reference/label", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ interpreter: name.trim(), id: t.id, labels: marks }) });
    if (!r.ok) { setErr(`Save failed (${r.status})`); return; }
    setDone((d0) => ({ ...d0, [t.id]: true }));
    get("/api/inventory/reference/agreement").then(setAgree).catch(() => undefined);
    if (tasks && i < tasks.length - 1) setI(i + 1);
  }
  return (
    <div className="acards">
      <article className="acard">
        <h4>Second-interpreter check<Info>Independent check of the dated reference. For every capture, mark whether a solar array is visible on the building under the red ring. The first interpreter's answers are not shown; agreement (Cohen's κ) is computed after you save.</Info></h4>
        <label className="field"><span>Your name</span><input className="txt" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Samra" maxLength={40} /></label>
        <div className="refnav">
          <button className="mini" disabled={i === 0} onClick={() => setI(i - 1)}>‹</button>
          <span className="small">Array {i + 1} of {tasks.length} · {Object.keys(done).length} saved this session</span>
          <button className="mini" disabled={i === tasks.length - 1} onClick={() => setI(i + 1)}>›</button>
        </div>
        <div className="chips">
          {t.captures.map((d) => (
            <figure key={d} className={`chip-cell ${marks[d] ?? ""}`}>
              <img src={`/api/inventory/reference/chip/${t.id}_${d}.jpg`} alt={`Capture ${d}`} loading="lazy" />
              <figcaption>{`${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6)}`}</figcaption>
              <div className="seg">
                {(["absent", "present", "unsure"] as Mark[]).map((m) => <button key={m} className={marks[d] === m ? "on" : ""} onClick={() => setMarks((x) => ({ ...x, [d]: m }))}>{m === "absent" ? "No PV" : m === "present" ? "PV" : "?"}</button>)}
              </div>
            </figure>
          ))}
        </div>
        <button className="primary" disabled={!ok} onClick={() => void save()}>Save and next</button>
      </article>
      {me?.captures ? (
        <article className="acard">
          <h4>Your agreement with the first interpreter</h4>
          <div className="kpi-grid three"><Kpi label="Cohen's κ" value={f(me.cohen_kappa, 2)} sub={`${me.captures} captures`} /><Kpi label="Raw agreement" value={pct(me.observed_agreement)} /><Kpi label="Same first-PV date" value={pct(me.same_first_present_capture)} sub={`${me.rows} arrays`} /></div>
        </article>
      ) : null}
    </div>
  );
}
