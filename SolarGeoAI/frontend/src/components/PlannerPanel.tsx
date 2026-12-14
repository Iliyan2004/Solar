import { useEffect, useState } from "react";
import { api } from "../services/api";
import Info from "./Info";
import type { Appliance, Preset, Recommendation } from "../types/api";

const f = (v: number, d = 0) => v.toLocaleString("en-US", { maximumFractionDigits: d });
type Unit = "W" | "kW" | "BTU/h" | "hp";
const TO_W: Record<Unit, number> = { W: 1, kW: 1000, "BTU/h": 0.29307, hp: 745.7 };

interface Row extends Appliance { id: number; unit: Unit; shown: number }

interface Props {
  aoiId: number | null; ready: boolean; hasResource: boolean; tilt: number; az: number;
  onHighlight(ids: string[]): void; onFly(lon: number, lat: number): void; onClose(): void;
}

let nid = 1;

export default function PlannerPanel({ aoiId, ready, hasResource, tilt, az, onHighlight, onFly, onClose }: Props) {
  const [presets, setPresets] = useState<Preset[]>([]);
  const [rows, setRows] = useState<Row[]>([]);
  const [consumers, setConsumers] = useState(1);
  const [battery, setBattery] = useState(0);
  const [basis, setBasis] = useState<"balanced" | "target_fraction" | "net_zero">("balanced");
  const [target, setTarget] = useState(0.7);
  const [strategy, setStrategy] = useState<"fewest_roofs" | "smallest_first" | "best_fit_single">("fewest_roofs");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [rec, setRec] = useState<Recommendation | null>(null);

  useEffect(() => { api.presets().then((p) => setPresets(p.appliances)).catch(() => undefined); }, []);
  useEffect(() => () => onHighlight([]), []); // eslint-disable-line react-hooks/exhaustive-deps

  const add = (p?: Preset) => setRows((r) => [...r, p
    ? { id: nid++, name: p.name, watts: p.watts, shown: p.watts, unit: "W", quantity: 1, hours_per_day: p.hours_per_day, start_hour: p.start_hour, duty_cycle: p.duty_cycle, season: p.season }
    : { id: nid++, name: "Custom load", watts: 100, shown: 100, unit: "W", quantity: 1, hours_per_day: 4, start_hour: 10, duty_cycle: 1, season: "all" }]);
  const upd = (id: number, patch: Partial<Row>) => setRows((r) => r.map((x) => {
    if (x.id !== id) return x;
    const y = { ...x, ...patch };
    y.watts = Math.max(0.001, y.shown * TO_W[y.unit]);
    return y;
  }));

  const dailyKwh = rows.reduce((s, r) => s + (r.watts * r.quantity * r.duty_cycle * r.hours_per_day) / 1000, 0) * consumers;

  async function run() {
    if (!aoiId) return;
    setBusy(true); setErr(null);
    try {
      const out = await api.recommend({
        aoi_id: aoiId, n_consumers: consumers, tilt_deg: tilt, azimuth_deg: az, target_solar_fraction: target, battery_kwh: battery, strategy, sizing_basis: basis,
        appliances: rows.map(({ name, watts, quantity, hours_per_day, start_hour, duty_cycle, season }) => ({ name, watts, quantity, hours_per_day, start_hour, duty_cycle, season })),
      });
      setRec(out);
      onHighlight((out.where.roofs ?? []).map((r) => r.building_id));
      const first = out.where.roofs?.[0];
      if (first) onFly(first.lon, first.lat);
    } catch (e) {
      setErr((e as Error).message); setRec(null); onHighlight([]);
    } finally { setBusy(false); }
  }

  const plan = rec?.plan;
  return (
    <section className="drawer planner" aria-label="Energy requirement planner">
      <div className="drawer-head"><h3>Energy planner<Info side="down">List what you need to run and for how long. The planner simulates every hour of 19 weather years for the selected area, sizes the PV, and ranks the roofs that can host it. Wattages are editable typical figures, not measurements.</Info></h3><button className="ghost x" onClick={onClose} aria-label="Close planner">×</button></div>
      {!ready && <p className="error small">Draw an area and retrieve buildings first.</p>}
      {ready && !hasResource && <p className="error small">Run “Solar resource” first (Analysis not available — processing required).</p>}
      <div className="btnrow wrap">
        <select aria-label="Add appliance" value="" onChange={(e) => { const p = presets.find((x) => x.name === e.target.value); if (p) add(p); }}>
          <option value="">Add a typical appliance…</option>
          {presets.map((p) => <option key={p.name} value={p.name}>{p.name} ({p.watts} W)</option>)}
        </select>
        <button onClick={() => add()}>Add custom</button>
      </div>
      {rows.length > 0 && (
        <table className="kv small apps">
          <thead><tr><th>Appliance</th><th>Power</th><th>Unit</th><th>Qty</th><th>h/day</th><th>From</th><th>Duty</th><th>Season</th><th /></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td><input value={r.name} onChange={(e) => upd(r.id, { name: e.target.value })} aria-label="Name" /></td>
                <td><input type="number" min={0.001} value={r.shown} onChange={(e) => upd(r.id, { shown: Number(e.target.value) })} aria-label="Power" /></td>
                <td><select value={r.unit} onChange={(e) => upd(r.id, { unit: e.target.value as Unit })} aria-label="Unit">{(Object.keys(TO_W) as Unit[]).map((u) => <option key={u}>{u}</option>)}</select></td>
                <td><input type="number" min={1} value={r.quantity} onChange={(e) => upd(r.id, { quantity: Math.max(1, Math.round(Number(e.target.value))) })} aria-label="Quantity" /></td>
                <td><input type="number" min={0} max={24} step={0.5} value={r.hours_per_day} onChange={(e) => upd(r.id, { hours_per_day: Math.min(24, Math.max(0, Number(e.target.value))) })} aria-label="Hours per day" /></td>
                <td><input type="number" min={0} max={23} value={r.start_hour} onChange={(e) => upd(r.id, { start_hour: Math.min(23, Math.max(0, Math.round(Number(e.target.value)))) })} aria-label="Start hour" /></td>
                <td><input type="number" min={0.05} max={1} step={0.05} value={r.duty_cycle} onChange={(e) => upd(r.id, { duty_cycle: Math.min(1, Math.max(0.05, Number(e.target.value))) })} aria-label="Duty cycle" /></td>
                <td><select value={r.season} onChange={(e) => upd(r.id, { season: e.target.value as Row["season"] })} aria-label="Season"><option value="all">all year</option><option value="summer">Apr–Oct</option><option value="winter">Nov–Feb</option></select></td>
                <td><button className="ghost" onClick={() => setRows((x) => x.filter((y) => y.id !== r.id))} aria-label="Remove">×</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="params">
        <label className="field"><span>Number of identical households / units</span><input type="number" min={1} value={consumers} onChange={(e) => setConsumers(Math.max(1, Math.round(Number(e.target.value))))} /></label>
        <label className="field"><span>Battery (kWh, 0 = none)</span><input type="number" min={0} value={battery} onChange={(e) => setBattery(Math.max(0, Number(e.target.value)))} /></label>
        <label className="field"><span>Size the PV for</span>
          <select value={basis} onChange={(e) => setBasis(e.target.value as typeof basis)}>
            <option value="balanced">Balanced (PV mostly used on site)</option>
            <option value="target_fraction">A solar share of consumption</option>
            <option value="net_zero">Annual energy balance</option>
          </select>
        </label>
        {basis === "target_fraction" && <label className="field"><span>Solar share target</span><input type="number" min={0.1} max={1} step={0.05} value={target} onChange={(e) => setTarget(Number(e.target.value))} /></label>}
        <label className="field"><span>Roof selection</span>
          <select value={strategy} onChange={(e) => setStrategy(e.target.value as typeof strategy)}>
            <option value="fewest_roofs">Fewest roofs (largest first)</option>
            <option value="smallest_first">Many small roofs (smallest first)</option>
            <option value="best_fit_single">Also list single roofs that fit</option>
          </select>
        </label>
        <p className="small">Entered demand: <b>{f(dailyKwh, 1)} kWh/day</b> ({f(dailyKwh * 365.25, 0)} kWh/year, upper bound for seasonal loads counted all year in this preview).</p>
      </div>
      <button className="primary" disabled={!ready || !hasResource || !rows.length || busy} onClick={() => void run()}>{busy ? "Simulating…" : "Recommend where and how much"}</button>
      {err && <p className="error" role="alert">{err}</p>}

      {rec && plan && (
        <div className="planout" aria-label="Planner results">
          <h4>How much</h4>
          <table className="kv small"><tbody>
            <tr><th>Sizing basis</th><td>{rec.sizing_basis_text}</td></tr>
            <tr><th>Recommended PV</th><td><b>{f(rec.required_kwp, 1)} kWp DC</b> (about {f(rec.required_kwp / 0.55, 0)} modules of 550 Wp)</td></tr>
            <tr><th>Annual consumption</th><td>{f(plan.load.annual_kwh)} kWh ({f(plan.load.daily_kwh_mean, 1)} kWh/day, peak {f(plan.load.peak_kw, 1)} kW)</td></tr>
            <tr><th>Yield of this orientation</th><td>{f(plan.specific_yield_kwh_kwp)} kWh/kWp/yr ({plan.orientation.tilt_deg}° / {plan.orientation.azimuth_deg}°)</td></tr>
            <tr><th>Most PV can supply, no battery</th><td>{f(plan.ceiling_solar_fraction_no_battery * 100, 0)}% of the load (the rest falls outside daylight)</td></tr>
          </tbody></table>
          <table className="kv small">
            <thead><tr><th>Option</th><th>PV kWp</th><th>Solar share (5–95%)</th><th>PV used on site</th><th>Grid import</th><th>Export</th></tr></thead>
            <tbody>
              {[["Balanced", plan.balanced], ["Annual balance", plan.net_zero]].map(([n, s]) => {
                const x = s as typeof plan.balanced;
                return <tr key={n as string}><th>{n as string}</th><td>{f(x.capacity_kwp, 1)}</td><td>{f(x.solar_fraction * 100, 0)}% ({f(x.solar_fraction_p05_p95[0] * 100, 0)}–{f(x.solar_fraction_p05_p95[1] * 100, 0)})</td><td>{x.self_consumption_of_pv !== null ? f(x.self_consumption_of_pv * 100, 0) + "%" : "—"}</td><td>{f(x.grid_import_kwh_year)} kWh</td><td>{f(x.grid_export_kwh_year)} kWh</td></tr>;
              })}
              {plan.sizing_for_solar_fraction.map((s) => (
                <tr key={s.target_solar_fraction}><th>{f(s.target_solar_fraction * 100, 0)}% share</th>
                  {s.reachable ? <><td>{f(s.capacity_kwp ?? 0, 1)}</td><td>{f((s.solar_fraction ?? 0) * 100, 0)}%</td><td>{s.self_consumption_of_pv != null ? f(s.self_consumption_of_pv * 100, 0) + "%" : "—"}{s.diminishing_returns ? " ⚠" : ""}</td><td>{f(s.grid_import_kwh_year ?? 0)} kWh</td><td>{f(s.grid_export_kwh_year ?? 0)} kWh</td></>
                    : <td colSpan={5} className="muted">{s.message}</td>}
                </tr>
              ))}
            </tbody>
          </table>
          <p className="small muted">⚠ Most of that PV output would be exported, not used. Annual energy balance counts exported energy as if consumed; the hourly solar share does not.</p>
          {plan.battery && <p className="small"><b>Battery {plan.battery.capacity_kwh} kWh</b> at {f(plan.battery.at_capacity_kwp, 1)} kWp: solar share {f(plan.battery.without_battery.solar_fraction * 100, 0)}% → {f(plan.battery.with_battery.solar_fraction * 100, 0)}%. {plan.battery.note}</p>}
          <Bars24 load={plan.load.profile_kw_by_month_hour} pv={plan.mean_diurnal_pv_kw_per_kwp} kwp={rec.required_kwp} />

          <h4>Where</h4>
          {rec.where.status !== "computed" ? <p className="muted">{rec.where.message}</p> : (
            <>
              <p className="small">Basis: {rec.where.basis}. The area can host about <b>{f(rec.where.area_available_kwp ?? 0, 0)} kWp</b> on {f(rec.where.n_roofs_with_capacity ?? 0)} roofs. {rec.where.requirement_met ? <>The requirement fits on <b>{rec.where.n_roofs_used}</b> roof(s), highlighted blue in 3D.</> : <b>Only {f(rec.where.assigned_kwp ?? 0, 1)} kWp can be placed; {f(rec.where.unmet_kwp ?? 0, 1)} kWp is unmet.</b>}</p>
              <table className="kv small">
                <thead><tr><th>Roof</th><th>Roof m²</th><th>Available kWp</th><th>Assign kWp</th><th>kWh/yr</th><th /></tr></thead>
                <tbody>{(rec.where.roofs ?? []).slice(0, 30).map((r) => (
                  <tr key={r.building_id}><td>{r.building_id.slice(-8)}</td><td>{f(r.roof_area_m2)}</td><td>{f(r.available_kwp, 1)}{r.n_panels_available ? ` (${r.n_panels_available} panels)` : ""}</td><td>{f(r.assigned_kwp, 1)}</td><td>{f(r.annual_kwh_if_assigned)}</td><td><button className="mini" onClick={() => onFly(r.lon, r.lat)}>Show</button></td></tr>
                ))}</tbody>
              </table>
              {rec.where.n_single_roofs_that_fit !== undefined && <p className="small">{rec.where.n_single_roofs_that_fit} single roofs could host the whole requirement.</p>}
              <p className="small muted">{rec.where.note}</p>
            </>
          )}
          <ul className="tight small muted">{plan.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
        </div>
      )}
    </section>
  );
}

function Bars24({ load, pv, kwp }: { load: number[][]; pv: number[]; kwp: number }) {
  const meanLoad = Array.from({ length: 24 }, (_, h) => load.reduce((s, r) => s + r[h], 0) / 12);
  const gen = pv.map((v) => v * kwp);
  const max = Math.max(...meanLoad, ...gen, 0.001);
  const W = 520, H = 150, L = 8, bw = (W - 2 * L) / 24;
  const y = (v: number) => H - 22 - (v / max) * (H - 40);
  const line = (a: number[]) => a.map((v, h) => `${h ? "L" : "M"}${(L + h * bw + bw / 2).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label="Average daily load versus modelled PV by hour">
      <text x={4} y={11} className="chart-title">Average day: load (blue) vs modelled PV at the recommended size (amber), kW</text>
      {meanLoad.map((v, h) => <rect key={h} x={L + h * bw + 1} y={y(v)} width={bw - 2} height={H - 22 - y(v)} fill="#3b82c4"><title>{`${h}:00 load ${v.toFixed(2)} kW`}</title></rect>)}
      <path d={line(gen)} fill="none" stroke="#f5b301" strokeWidth="2.5" />
      {[0, 6, 12, 18].map((h) => <text key={h} x={L + h * bw} y={H - 6} className="chart-lbl">{h}:00</text>)}
      <text x={W - 6} y={H - 6} textAnchor="end" className="chart-lbl">peak {max.toFixed(1)} kW</text>
    </svg>
  );
}
