import { SIZE_CLASSES, SUITABILITY } from "../layers/buildingStyle";
import type { BuildingStats, ExistingResult, OptSummary, Q3, ResourceInfo, RoofResult, YieldCell } from "../types/api";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const fmt = (v: number, d = 0) => v.toLocaleString("en-US", { maximumFractionDigits: d });

function niceMax(v: number): number {
  const p = Math.pow(10, Math.floor(Math.log10(v || 1)));
  const f = v / p;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p;
}

/** Vertical bars with a light grid and value labels. */
function Bars({ labels, values, color, unit, title, decimals = 0 }: { labels: string[]; values: number[]; color: string; unit: string; title: string; decimals?: number }) {
  const W = 420, H = 170, L = 38, B = 22, T = 18;
  const max = niceMax(Math.max(...values, 1));
  const bw = (W - L - 8) / values.length;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label={title}>
      <text x={L} y={11} className="chart-title">{title} ({unit})</text>
      {[0, 0.5, 1].map((t) => (
        <g key={t}>
          <line x1={L} x2={W - 4} y1={H - B - t * (H - B - T)} y2={H - B - t * (H - B - T)} className="grid" />
          <text x={L - 4} y={H - B - t * (H - B - T) + 3} textAnchor="end" className="chart-lbl">{fmt(max * t, max < 10 ? 1 : 0)}</text>
        </g>
      ))}
      {values.map((v, i) => {
        const h = (v / max) * (H - B - T);
        return (
          <g key={labels[i]}>
            <rect x={L + i * bw + 2} y={H - B - h} width={bw - 4} height={h} rx={2} fill={color} />
            {values.length <= 8 && <text x={L + i * bw + bw / 2} y={H - B - h - 3} textAnchor="middle" className="chart-num">{fmt(v, decimals)}</text>}
            <text x={L + i * bw + bw / 2} y={H - 8} textAnchor="middle" className="chart-lbl">{labels[i]}</text>
          </g>
        );
      })}
    </svg>
  );
}

export function SizeChart({ stats }: { stats: BuildingStats }) {
  const keys = ["lt_20_m2", "20_50_m2", "50_100_m2", "100_400_m2", "ge_400_m2"];
  const vals = keys.map((k) => stats.size_classes[k] ?? 0);
  const max = niceMax(Math.max(...vals, 1));
  return (
    <svg viewBox="0 0 420 170" className="chart" role="img" aria-label="Buildings by footprint size class">
      <text x={38} y={11} className="chart-title">Buildings by footprint size (count)</text>
      {vals.map((v, i) => {
        const h = (v / max) * 120;
        const x = 44 + i * 74;
        return (
          <g key={keys[i]}>
            <rect x={x} y={142 - h} width={58} height={h} rx={3} fill={SIZE_CLASSES[i].color} />
            <text x={x + 29} y={137 - h} textAnchor="middle" className="chart-num">{fmt(v)}</text>
            <text x={x + 29} y={158} textAnchor="middle" className="chart-lbl">{SIZE_CLASSES[i].label}</text>
          </g>
        );
      })}
    </svg>
  );
}

export function MonthlyYield({ res }: { res: ResourceInfo }) {
  const m = res.annual.reference_system.monthly_kwh_ac;
  return <Bars title="Monthly AC yield of a 1 kWp system" unit="kWh" color="#f5b301" labels={MONTHS} values={MONTHS.map((_, i) => m[String(i + 1)] ?? 0)} />;
}

export function MonthlyGhi({ res }: { res: ResourceInfo }) {
  const m = res.monthly.ghi_kwh_m2;
  return <Bars title="Monthly global horizontal irradiation" unit="kWh/m²" color="#ff8f1f" labels={MONTHS} values={MONTHS.map((_, i) => m[String(i + 1)] ?? 0)} />;
}

/** Orientation grid of annual specific yield; colour scale from the table's own min to max. */
export function OrientationGrid({ cells, chosen }: { cells: YieldCell[]; chosen?: { tilt: number; az: number } }) {
  const tilts = [...new Set(cells.map((c) => c.tilt_deg))].sort((a, b) => a - b);
  const azs = [...new Set(cells.map((c) => c.azimuth_deg))].sort((a, b) => a - b);
  const vals = cells.map((c) => c.specific_yield_kwh_kwp);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const get = (t: number, a: number) => cells.find((c) => c.tilt_deg === t && c.azimuth_deg === a)?.specific_yield_kwh_kwp ?? 0;
  const col = (v: number) => {
    const x = (v - lo) / (hi - lo || 1);
    return `rgb(${Math.round(30 + 215 * x)}, ${Math.round(70 + 110 * x)}, ${Math.round(120 - 100 * x)})`;
  };
  const azName = (a: number) => ({ 90: "E", 135: "SE", 180: "S", 225: "SW", 270: "W" } as Record<number, string>)[a] ?? String(a);
  return (
    <div className="ogrid" role="table" aria-label="Annual specific yield by tilt and azimuth">
      <div className="chart-title">Annual AC yield (kWh per kWp) by tilt and azimuth</div>
      <table>
        <thead><tr><th>Tilt \ Azimuth</th>{azs.map((a) => <th key={a}>{azName(a)} {a}°</th>)}</tr></thead>
        <tbody>
          {tilts.map((t) => (
            <tr key={t}>
              <th>{t}°</th>
              {azs.map((a) => {
                const v = get(t, a);
                const sel = chosen && chosen.tilt === t && chosen.az === a;
                return <td key={a} style={{ background: col(v) }} className={sel ? "sel" : ""}>{fmt(v)}</td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="small muted">Simulated with pvlib on the PVGIS-ERA5 hourly series. Brightest cell is the best orientation in this table, not a universal optimum.</p>
    </div>
  );
}

/** Horizontal bar with a 5-95 % whisker, for one quantity. */
function RangeBar({ label, q, max, color, unit, scale }: { label: string; q: Q3; max: number; color: string; unit: string; scale: number }) {
  const W = 420, L = 120, R = 70, y = 0;
  const x = (v: number) => L + (v / scale / max) * (W - L - R);
  return (
    <g transform={`translate(0 ${y})`}>
      <text x={L - 8} y={14} textAnchor="end" className="chart-lbl big">{label}</text>
      <rect x={L} y={4} width={Math.max(1, x(q[1]) - L)} height={16} rx={2} fill={color} />
      <line x1={x(q[0])} x2={x(q[2])} y1={12} y2={12} className="whisker" />
      <line x1={x(q[0])} x2={x(q[0])} y1={7} y2={17} className="whisker" />
      <line x1={x(q[2])} x2={x(q[2])} y1={7} y2={17} className="whisker" />
      <text x={x(q[2]) + 6} y={16} className="chart-num left">{fmt(q[1] / scale, q[1] / scale < 10 ? 2 : 1)} {unit}</text>
    </g>
  );
}

export function ExistingVsPotential({ existing, roofs }: { existing: ExistingResult | null; roofs: RoofResult | null }) {
  if (!existing && !roofs) return <p className="muted">Run “Existing PV” and “Rooftop screening” to compare.</p>;
  const capMax = Math.max(existing?.capacity_kwp_dc_q05_q50_q95[2] ?? 0, roofs?.aggregate_capacity_kwp_q05_q50_q95[2] ?? 0) / 1000;
  const enMax = Math.max(existing?.annual_kwh_ac_q05_q50_q95[2] ?? 0, roofs?.aggregate_energy_kwh_q05_q50_q95[2] ?? 0) / 1e6;
  return (
    <svg viewBox="0 0 420 172" className="chart" role="img" aria-label="Existing mapped PV versus screening potential, with 90% intervals">
      <text x={8} y={11} className="chart-title">Capacity, MWp DC (bar = median, whisker = 90% interval)</text>
      <g transform="translate(0 18)">
        {existing && <RangeBar label="Mapped existing (floor)" q={existing.capacity_kwp_dc_q05_q50_q95} max={niceMax(capMax)} color="#ff6b1a" unit="MWp" scale={1000} />}
        {roofs && <g transform="translate(0 28)"><RangeBar label="Screening potential" q={roofs.aggregate_capacity_kwp_q05_q50_q95} max={niceMax(capMax)} color="#4ade80" unit="MWp" scale={1000} /></g>}
      </g>
      <text x={8} y={96} className="chart-title">Annual AC generation, GWh</text>
      <g transform="translate(0 103)">
        {existing && <RangeBar label="Mapped existing (floor)" q={existing.annual_kwh_ac_q05_q50_q95} max={niceMax(enMax)} color="#ff6b1a" unit="GWh" scale={1e6} />}
        {roofs && <g transform="translate(0 28)"><RangeBar label="Screening potential" q={roofs.aggregate_energy_kwh_q05_q50_q95} max={niceMax(enMax)} color="#4ade80" unit="GWh" scale={1e6} /></g>}
      </g>
    </svg>
  );
}

export function SuitabilityChart({ roofs }: { roofs: RoofResult }) {
  const n = roofs.n_by_suitability;
  const total = n.suitable + n.marginal + n.unsuitable || 1;
  const parts = [
    { key: "suitable", v: n.suitable, color: SUITABILITY[0].color, label: "Suitable" },
    { key: "marginal", v: n.marginal, color: SUITABILITY[1].color, label: "Marginal" },
    { key: "unsuitable", v: n.unsuitable, color: SUITABILITY[2].color, label: "Unsuitable" },
  ];
  let x = 8;
  return (
    <svg viewBox="0 0 420 110" className="chart" role="img" aria-label="Rooftop suitability distribution">
      <text x={8} y={11} className="chart-title">Roofs by screening suitability (count)</text>
      {parts.map((p) => {
        const w = (p.v / total) * 404;
        const r = <g key={p.key}><rect x={x} y={24} width={w} height={30} fill={p.color} /><text x={x + w / 2} y={43} textAnchor="middle" className="chart-num dark">{w > 40 ? fmt(p.v) : ""}</text></g>;
        x += w;
        return r;
      })}
      {parts.map((p, i) => (
        <g key={p.key} transform={`translate(${8 + i * 136} 78)`}>
          <rect width={10} height={10} fill={p.color} rx={2} />
          <text x={16} y={9} className="chart-lbl big">{p.label} {fmt(p.v)} ({((p.v / total) * 100).toFixed(0)}%)</text>
        </g>
      ))}
    </svg>
  );
}

/** Additional capacity and generation of each optimization objective, beside the mapped existing PV (a floor). */
export function ObjectivesChart({ opt, existing }: { opt: OptSummary; existing: ExistingResult | null }) {
  const rows: { label: string; cap: number; en: number; color: string; ci?: Q3 }[] = [];
  if (existing) rows.push({ label: "Mapped existing (floor)", cap: existing.capacity_kwp_dc_q05_q50_q95[1] / 1000, en: existing.annual_kwh_ac_q05_q50_q95[1] / 1e6, color: "#ff6b1a" });
  if (opt.max_capacity) rows.push({ label: "Additional: max capacity", cap: opt.max_capacity.capacity_kwp_dc / 1000, en: opt.max_capacity.energy_kwh_ac / 1e6, color: "#4ade80", ci: opt.max_capacity.energy_kwh_ac_q05_q50_q95 });
  if (opt.max_energy) rows.push({ label: "Additional: max energy", cap: opt.max_energy.capacity_kwp_dc / 1000, en: opt.max_energy.energy_kwh_ac / 1e6, color: "#ff8f1f", ci: opt.max_energy.energy_kwh_ac_q05_q50_q95 });
  const capMax = niceMax(Math.max(...rows.map((r) => r.cap), 0.001));
  const enMax = niceMax(Math.max(...rows.map((r) => r.en), 0.001));
  const L = 140, W = 420, bar = (v: number, m: number) => Math.max(1, (v / m) * (W - L - 70));
  return (
    <svg viewBox={`0 0 ${W} ${rows.length * 44 + 40}`} className="chart" role="img" aria-label="Additional capacity and generation by optimization objective">
      <text x={8} y={11} className="chart-title">Capacity, MWp DC (top bar) and generation, GWh/yr AC (bottom bar)</text>
      {rows.map((r, i) => (
        <g key={r.label} transform={`translate(0 ${22 + i * 44})`}>
          <text x={L - 8} y={13} textAnchor="end" className="chart-lbl big">{r.label}</text>
          <rect x={L} y={3} width={bar(r.cap, capMax)} height={12} rx={2} fill={r.color} />
          <text x={L + bar(r.cap, capMax) + 6} y={13} className="chart-num left">{fmt(r.cap, 2)} MWp</text>
          <rect x={L} y={19} width={bar(r.en, enMax)} height={12} rx={2} fill={r.color} opacity={0.6} />
          <text x={L + bar(r.en, enMax) + 6} y={29} className="chart-num left">{fmt(r.en, 1)} GWh</text>
        </g>
      ))}
    </svg>
  );
}
