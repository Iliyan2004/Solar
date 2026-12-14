import { useState } from "react";
import Info from "./Info";
import type { AnswerStatus, Answers, PlacementRow } from "../types/api";

const f = (v: number, d = 0) => v.toLocaleString("en-US", { maximumFractionDigits: d });
const STATUS_LABEL: Record<string, string> = { observed: "Observed", estimate: "Estimate", scenario: "What-if scenario", not_available: "Not available", unquantified: "Unquantified" };

function Badge({ s }: { s: AnswerStatus | string }) {
  return <span className={`abadge ${s}`}>{STATUS_LABEL[s] ?? s}</span>;
}

function Card({ n, q, status, children, reliability }: { n: number; q: string; status: AnswerStatus; children: React.ReactNode; reliability?: string }) {
  return (
    <section className="acard" aria-label={`Question ${n}`}>
      <header>
        <span className="qn">Q{n}</span>
        <h4>{q}</h4>
        <Badge s={status} />
      </header>
      {children}
      {reliability && <p className="rel"><b>How reliable:</b> {reliability}</p>}
    </section>
  );
}

function NotAvail({ msg }: { msg?: string }) {
  return <p className="muted">{msg ?? "Analysis not available — processing required."}</p>;
}

const PLACE_COLOR: Record<string, string> = { rooftop: "#ff6b1a", ground: "#4ade80", uncertain: "#f5e663", unclassified: "#7f8da5" };

function PlacementBar({ rows }: { rows: Record<string, PlacementRow> }) {
  const order = ["rooftop", "ground", "uncertain", "unclassified"].filter((k) => rows[k]);
  const total = order.reduce((s, k) => s + rows[k].area_m2, 0) || 1;
  return (
    <div>
      <div className="stack" role="img" aria-label="Share of mapped outline area by placement">
        {order.map((k) => (
          <div key={k} style={{ width: `${(rows[k].area_m2 / total) * 100}%`, background: PLACE_COLOR[k] }} title={`${k}: ${f((rows[k].area_m2 / total) * 100, 1)}%`} />
        ))}
      </div>
      <table className="kv small">
        <thead><tr><th>Placement</th><th>Installations</th><th>Capacity (median)</th><th>Share of area</th></tr></thead>
        <tbody>
          {order.map((k) => (
            <tr key={k}>
              <th><span className="dot" style={{ background: PLACE_COLOR[k] }} />{k}</th>
              <td>{f(rows[k].n)}</td>
              <td>{f(rows[k].capacity_mwp_median, 1)} MWp</td>
              <td>{f(rows[k].share_of_area * 100, 1)}%</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Horizontal bars. */
function HBars({ items, unit, color = "#f5b301" }: { items: { label: string; value: number; sub?: string }[]; unit: string; color?: string }) {
  const max = Math.max(...items.map((i) => i.value), 1);
  return (
    <div className="hbars">
      {items.map((i) => (
        <div key={i.label} className="hrow">
          <span className="hl" title={i.label}>{i.label}</span>
          <span className="hbar"><i style={{ width: `${(i.value / max) * 100}%`, background: color }} /></span>
          <span className="hv">{f(i.value, i.value < 10 ? 1 : 0)} {unit}{i.sub && <em> {i.sub}</em>}</span>
        </div>
      ))}
    </div>
  );
}

/** Bearing rose: bars of the long-axis bearing, 0 to 180 degrees clockwise from north (axis, not direction). */
function Rose({ edges, counts }: { edges: number[]; counts: number[] }) {
  const max = Math.max(...counts, 1);
  const cx = 80, cy = 80, R = 62;
  const wedge = (a0: number, a1: number, r: number) => {
    const p = (a: number, rr: number) => [cx + rr * Math.sin((a * Math.PI) / 180), cy - rr * Math.cos((a * Math.PI) / 180)];
    const [x0, y0] = p(a0, r), [x1, y1] = p(a1, r);
    return `M ${cx} ${cy} L ${x0} ${y0} A ${r} ${r} 0 0 1 ${x1} ${y1} Z`;
  };
  return (
    <svg viewBox="0 0 160 160" className="chart rose" role="img" aria-label="Outline long-axis bearing distribution">
      <circle cx={cx} cy={cy} r={R} className="grid" fill="none" />
      {counts.map((c, i) => {
        const r = Math.sqrt(c / max) * R;
        return (
          <g key={i}>
            <path d={wedge(edges[i], edges[i + 1], r)} fill="#ff8f1f" opacity={0.85} />
            <path d={wedge(edges[i] + 180, edges[i + 1] + 180, r)} fill="#ff8f1f" opacity={0.85} />
          </g>
        );
      })}
      {[["N", 80, 10], ["E", 152, 83], ["S", 80, 156], ["W", 8, 83]].map(([t, x, y]) => <text key={String(t)} x={x as number} y={y as number} textAnchor="middle" className="chart-lbl big">{t}</text>)}
    </svg>
  );
}

interface Props {
  answers: Answers | null;
  scope: "region" | "aoi";
  canUseAoi: boolean;
  loading: boolean;
  error: string | null;
  showRegionPv: boolean;
  onScope(s: "region" | "aoi"): void;
  onToggleRegionPv(v: boolean): void;
  onFly(lon: number, lat: number): void;
  onClose(): void;
}

export default function AnswersPanel({ answers: a, scope, canUseAoi, loading, error, showRegionPv, onScope, onToggleRegionPv, onFly, onClose }: Props) {
  const [recall, setRecall] = useState(0.5);
  return (
    <aside className="drawer answers" aria-label="Key questions">
      <header className="drawer-head">
        <h3>Key questions<Info side="down">Computed from stored data on request. Badges: observed = a person mapped it, estimate = a stated model, scenario = a what-if, n/a = not run.</Info></h3>
        <div className="seg" role="group" aria-label="Scope">
          <button className={scope === "region" ? "on" : ""} onClick={() => onScope("region")}>All Islamabad</button>
          <button className={scope === "aoi" ? "on" : ""} disabled={!canUseAoi} onClick={() => onScope("aoi")} title={canUseAoi ? undefined : "Draw an area and retrieve buildings first"}>Selected area</button>
        </div>
        <button onClick={onClose} aria-label="Close" className="x">×</button>
      </header>
      {loading && <p className="muted">Computing…</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {a && !loading && (
        <div className="acards">
          <Card n={1} q={a.q1.question} status={a.q1.status} reliability={a.q1.reliability}>
            {a.q1.capacity_mwp_q05_q50_q95 ? (
              <>
                <div className="big">≥ {f(a.q1.capacity_mwp_q05_q50_q95[1], 1)} <small>MWp DC</small></div>
                <p className="small">90% interval {f(a.q1.capacity_mwp_q05_q50_q95[0], 1)}–{f(a.q1.capacity_mwp_q05_q50_q95[2], 1)} MWp · {f(a.q1.n_installations ?? 0)} mapped installations · {f(a.q1.outline_area_m2 ?? 0)} m² of outlines
                  {a.q1.annual_generation_gwh_q05_q50_q95 && <> · about {f(a.q1.annual_generation_gwh_q05_q50_q95[1], 1)} GWh/yr ({f(a.q1.annual_generation_gwh_q05_q50_q95[0], 1)}–{f(a.q1.annual_generation_gwh_q05_q50_q95[2], 1)})</>}</p>
                <p className="small muted">Conversion {a.conversion.median_kwp_per_m2} kWp/m² ({a.conversion.p05}–{a.conversion.p95}): {a.conversion.basis}.</p>
              </>
            ) : <NotAvail msg={a.q1.message} />}
          </Card>

          <Card n={2} q={a.q2.question} status={a.q2.status} reliability={a.q2.reliability}>
            {a.q2.top_cells ? (
              <>
                <p className="small">{f(a.q2.n_installations ?? 0)} installations across {f(a.q2.n_cells_with_pv ?? 0)} grid cells of {a.q2.grid_cell_deg}° (~2 km). The ten densest cells hold {f((a.q2.share_in_top10_cells ?? 0) * 100, 0)}% of mapped outline area.</p>
                <label className="chk"><input type="checkbox" checked={showRegionPv} onChange={(e) => onToggleRegionPv(e.target.checked)} /> Show all mapped PV in Islamabad on the map (coloured by rooftop / ground)</label>
                <table className="kv small">
                  <thead><tr><th>Densest cells</th><th>Installations</th><th>Capacity</th><th /></tr></thead>
                  <tbody>
                    {a.q2.top_cells.slice(0, 6).map((c) => (
                      <tr key={`${c.lon},${c.lat}`}>
                        <th>{c.lat.toFixed(3)}°N {c.lon.toFixed(3)}°E</th><td>{f(c.n)}</td><td>{f(c.capacity_mwp_median, 1)} MWp</td>
                        <td><button className="mini" onClick={() => onFly(c.lon, c.lat)}>Show</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            ) : <NotAvail msg={a.q2.message} />}
          </Card>

          <Card n={3} q={a.q3.question} status={a.q3.status} reliability={a.q3.reliability}>
            {a.q3.placement ? (<><PlacementBar rows={a.q3.placement} /><p className="small muted">{a.q3.rule}</p></>) : <NotAvail msg={a.q3.message} />}
          </Card>

          <Card n={4} q={a.q4.question} status={a.q4.status} reliability={a.q4.reliability}>
            {a.q4.rows ? (
              <>
                <HBars items={a.q4.rows.filter((r) => r.province !== "Unassigned").map((r) => ({ label: r.province.replace(" Capital Territory", " (ICT)"), value: r.capacity_mwp_median, sub: `${f(r.n_installations)} inst.` }))} unit="MWp" />
                <p className="small muted">{f(a.q4.n_total ?? 0)} installations mapped nationally. This is a statewide view and does not change with the selected area.</p>
              </>
            ) : <NotAvail msg={a.q4.message} />}
          </Card>

          <Card n={5} q={a.q5.question} status={a.q5.status} reliability={a.q5.reliability}>
            <h5>Measured: large arrays that published inventories list</h5>
            {typeof a.q5.measured.large_arrays_vs_published_inventories === "string" ? (
              <p className="small muted">{a.q5.measured.large_arrays_vs_published_inventories}</p>
            ) : (
              <table className="kv small">
                <thead><tr><th>Inventory</th><th>Arrays here</th><th>Not in OSM</th><th>Their capacity*</th></tr></thead>
                <tbody>
                  {Object.entries(a.q5.measured.large_arrays_vs_published_inventories).map(([k, v]) => (
                    <tr key={k}><th title={k}>{k.split(" (")[0]}</th>
                      {v.error ? <td colSpan={3} className="muted">{v.error}</td> : <><td>{f(v.n_reference ?? 0)}</td><td>{f(v.n_not_in_osm ?? 0)}</td><td>{f(v.not_in_osm_capacity_mwp_median ?? 0, 1)} MWp</td></>}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <p className="small muted">*outline area × {a.conversion.median_kwp_per_m2} kWp/m². Published inventories differ in date and scope and are compared, never merged.</p>
            <h5>Unmapped rooftop PV: AI detection</h5>
            <NotAvail msg={a.q5.measured.ai_detection_of_unmapped_pv.message} />
            <h5>What-if: assumed OSM recall <Badge s="scenario" /></h5>
            {a.q5.what_if_recall.length > 0 ? (() => {
              const base = a.q5.what_if_recall.find((s) => s.assumed_osm_recall === 1)!;
              const n = base.implied_total_installations;
              const cap = base.implied_total_capacity_mwp;
              return (
                <div>
                  <label className="field"><span>Share of real installations mapped in OSM: <b>{Math.round(recall * 100)}%</b></span>
                    <input type="range" min={0.05} max={1} step={0.05} value={recall} onChange={(e) => setRecall(Number(e.target.value))} aria-label="Assumed OSM recall" />
                  </label>
                  <p className="small">If that were true: about <b>{f(n / recall)}</b> installations exist, <b>{f(n / recall - n)}</b> unmapped, total about <b>{f(cap / recall, 1)} MWp</b>. This is arithmetic from an assumed recall, not a measurement.</p>
                </div>
              );
            })() : <NotAvail />}
          </Card>

          <Card n={6} q={a.q6.question} status={a.q6.status} reliability={a.q6.reliability}>
            {a.q6.size_classes && a.q6.outline_area_quantiles_m2 ? (
              <>
                <p className="small">Median outline <b>{f(a.q6.outline_area_quantiles_m2["0.5"])} m²</b> (middle half {f(a.q6.outline_area_quantiles_m2["0.25"])}–{f(a.q6.outline_area_quantiles_m2["0.75"])} m²; 95th percentile {f(a.q6.outline_area_quantiles_m2["0.95"])} m²), about <b>{f(a.q6.typical_capacity_kwp_median ?? 0, 1)} kWp</b> for a median installation.</p>
                <HBars items={a.q6.size_classes.map((c) => ({ label: c.class, value: c.n }))} unit="" color="#ff8f1f" />
                <div className="rose-row">
                  {a.q6.axis_bearing_hist && <Rose edges={a.q6.axis_bearing_hist.bin_edges_deg} counts={a.q6.axis_bearing_hist.counts} />}
                  <p className="small muted">{a.q6.orientation_note}</p>
                </div>
                {a.q6.proposed_layout_orientation && <p className="small">Proposed (not existing) layout orientations: {Object.entries(a.q6.proposed_layout_orientation).map(([k, v]) => `${k}: ${f(v)} panels`).join("; ")}.</p>}
              </>
            ) : <NotAvail msg={a.q6.message} />}
          </Card>

          <Card n={7} q={a.q7.question} status={a.q7.status}>
            <p className="small">{a.q7.summary}</p>
            <table className="kv small ledger">
              <thead><tr><th>Source</th><th>Status</th><th>Effect</th><th>How handled</th></tr></thead>
              <tbody>
                {a.q7.items.map((i) => (
                  <tr key={i.source}><th>{i.source}</th><td><Badge s={i.status === "measured" ? "observed" : i.status === "not_available" ? "not_available" : i.status === "assumed range" ? "scenario" : "unquantified"} /> <span className="muted">{i.status}</span></td><td>{i.effect}</td><td>{i.how_handled}</td></tr>
                ))}
              </tbody>
            </table>
          </Card>
        </div>
      )}
    </aside>
  );
}
