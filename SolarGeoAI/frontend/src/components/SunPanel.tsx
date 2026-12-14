import { useEffect, useMemo, useState } from "react";
import { doyOf, dayOfYearToMD, fmtHour, nowPkt, pktToUtc, sunAt, sunPath, sunTimes, type Sun } from "../lib/sun";
import type { Cycles, Forecast } from "../types/api";

export type CloudMode = "forecast" | "clear" | "partly" | "overcast" | "climate";
const CLOUD_PCT: Record<string, number> = { clear: 5, partly: 50, overcast: 95 };

interface Props {
  lat: number; lon: number; tilt: number; az: number;
  cycles: Cycles | null; forecast: Forecast | null; forecastError: string | null;
  onSun(s: Sun | null, cloud: number): void;
  onClose(): void;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function PathSvg({ pts, cur }: { pts: { az: number; alt: number }[]; cur: Sun }) {
  // Polar sky plot: centre = zenith, rim = horizon, north up.
  const R = 62, c = 70;
  const xy = (s: { az: number; alt: number }) => {
    const r = ((90 - Math.max(s.alt, 0)) / 90) * R, a = (s.az * Math.PI) / 180;
    return [c + r * Math.sin(a), c - r * Math.cos(a)];
  };
  const d = pts.filter((p) => p.alt >= 0).map((p, i) => `${i ? "L" : "M"}${xy(p).map((v) => v.toFixed(1)).join(",")}`).join(" ");
  const [cx, cy] = xy(cur);
  return (
    <svg viewBox="0 0 140 140" width="140" height="140" role="img" aria-label="Sun path across the sky for the chosen day">
      <circle cx={c} cy={c} r={R} fill="none" stroke="#33415c" /><circle cx={c} cy={c} r={R / 3 * 2} fill="none" stroke="#243049" /><circle cx={c} cy={c} r={R / 3} fill="none" stroke="#243049" />
      <text x={c} y={8} textAnchor="middle" className="chart-lbl">N</text><text x={c} y={138} textAnchor="middle" className="chart-lbl">S</text>
      <text x={134} y={c + 3} textAnchor="middle" className="chart-lbl">E</text><text x={6} y={c + 3} textAnchor="middle" className="chart-lbl">W</text>
      <path d={d} fill="none" stroke="#f5b301" strokeWidth="2" />
      {cur.alt > 0 ? <circle cx={cx} cy={cy} r="5" fill="#ffd34d" stroke="#fff" /> : <text x={c} y={c} textAnchor="middle" className="chart-lbl">sun below horizon</text>}
    </svg>
  );
}

export default function SunPanel({ lat, lon, tilt, az, cycles, forecast, forecastError, onSun, onClose }: Props) {
  const now = useMemo(nowPkt, []);
  const [doy, setDoy] = useState(doyOf(now.y, now.m, now.d));
  const [hour, setHour] = useState(Math.round(now.hour * 4) / 4);
  const [cloudMode, setCloudMode] = useState<CloudMode>("forecast");
  const [play, setPlay] = useState(false);
  const { m, d } = dayOfYearToMD(now.y, doy);
  const when = pktToUtc(now.y, m, d, hour);
  const sun = sunAt(lat, lon, when);
  const times = sunTimes(lat, lon, now.y, m, d);
  const path = useMemo(() => sunPath(lat, lon, now.y, m, d), [lat, lon, now.y, m, d]);

  // Forecast values apply only inside the forecast window; outside it the user picks a stated cloud condition or the climatology.
  const fIdx = useMemo(() => {
    if (!forecast) return -1;
    const key = `${now.y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")} ${String(Math.floor(hour)).padStart(2, "0")}:00`;
    return forecast.time_local.indexOf(key);
  }, [forecast, now.y, m, d, hour]);
  const fc = forecast && fIdx >= 0 ? forecast.hourly : null;
  const climCloud = cycles ? 100 * (1 - cycles.cloud.annual_share_of_daylight_hours.clear - 0.5 * cycles.cloud.annual_share_of_daylight_hours.partly_cloudy) : 0;
  const monthShare = cycles ? { clear: cycles.cloud.monthly_share.clear[m - 1], partly: cycles.cloud.monthly_share.partly_cloudy[m - 1], over: cycles.cloud.monthly_share.overcast[m - 1] } : null;
  const clim = monthShare ? 100 * (0.5 * monthShare.partly + 0.95 * monthShare.over + 0.05 * monthShare.clear) : climCloud;
  const cloud = cloudMode === "forecast" ? (fc ? Number(fc.cloud_cover[fIdx] ?? 0) : clim) : cloudMode === "climate" ? clim : CLOUD_PCT[cloudMode];
  const usedForecast = cloudMode === "forecast" && !!fc;

  useEffect(() => { onSun(sun, cloud); }, [doy, hour, cloud, lat, lon]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!play) return;
    const t = setInterval(() => setHour((h) => (h + 0.25) % 24), 250);
    return () => clearInterval(t);
  }, [play]);
  useEffect(() => () => onSun(null, 0), []); // eslint-disable-line react-hooks/exhaustive-deps

  // Panel-plane irradiance from the same stored series: representative (mean) value for this month and hour.
  const hm = cycles?.heatmap;
  const ghiMean = hm ? hm.ghi_w_m2[m - 1][Math.floor(hour) % 24] : null;
  const pvMean = hm ? hm.ac_kw_per_kwp[m - 1][Math.floor(hour) % 24] : null;
  const setNow = () => { setDoy(doyOf(now.y, now.m, now.d)); setHour(Math.round(now.hour * 4) / 4); setCloudMode("forecast"); };
  const solstice = (mm: number, dd: number) => { setDoy(doyOf(now.y, mm, dd)); setPlay(false); };

  return (
    <section className="sunpanel" aria-label="Sun and weather controls">
      <header><h4>Sun, weather and cycles</h4><button className="ghost x" onClick={onClose} aria-label="Close sun panel">×</button></header>
      <div className="sunrow">
        <PathSvg pts={path} cur={sun} />
        <table className="kv small">
          <tbody>
            <tr><th>Date, local (UTC+5)</th><td>{d} {MONTHS[m - 1]} {now.y} · {fmtHour(hour)}</td></tr>
            <tr><th>Sun elevation</th><td>{sun.alt.toFixed(1)}°</td></tr>
            <tr><th>Sun azimuth</th><td>{sun.az.toFixed(1)}° (0 = N, 90 = E)</td></tr>
            <tr><th>Sunrise / noon / sunset</th><td>{fmtHour(times.sunrise)} / {fmtHour(times.solarNoon)} / {fmtHour(times.sunset)}</td></tr>
            <tr><th>Day length</th><td>{times.sunrise !== null && times.sunset !== null ? `${(times.sunset - times.sunrise).toFixed(1)} h` : "—"}</td></tr>
            <tr><th>Panel tilt / azimuth</th><td>{tilt}° / {az}°</td></tr>
          </tbody>
        </table>
      </div>
      <label className="field"><span>Time of day</span><input type="range" min={0} max={23.75} step={0.25} value={hour} onChange={(e) => { setPlay(false); setHour(Number(e.target.value)); }} /></label>
      <label className="field"><span>Day of year</span><input type="range" min={1} max={365} step={1} value={doy} onChange={(e) => { setPlay(false); setDoy(Number(e.target.value)); }} /></label>
      <div className="btnrow">
        <button onClick={() => setPlay((p) => !p)} aria-pressed={play}>{play ? "Pause" : "Play day"}</button>
        <button className="ghost" onClick={setNow}>Now</button>
        <button className="ghost" onClick={() => solstice(6, 21)}>Jun solstice</button>
        <button className="ghost" onClick={() => solstice(12, 21)}>Dec solstice</button>
        <button className="ghost" onClick={() => solstice(3, 20)}>Equinox</button>
      </div>
      <div className="sub">Cloud condition for the 3D light</div>
      <div className="seg three" role="group" aria-label="Cloud condition">
        {(["forecast", "climate", "clear", "partly", "overcast"] as CloudMode[]).map((k) => (
          <button key={k} className={cloudMode === k ? "on" : ""} onClick={() => setCloudMode(k)}>{({ forecast: "Forecast", climate: "Typical", clear: "Clear", partly: "Partly", overcast: "Overcast" } as Record<string, string>)[k]}</button>
        ))}
      </div>
      <p className="small muted">
        Cloud cover shown: {cloud.toFixed(0)}% — {usedForecast ? "Open-Meteo forecast for this hour" : cloudMode === "forecast" ? (forecastError ? "forecast unavailable, falling back to the monthly climatology" : "this hour is outside the forecast window; monthly climatology used") : cloudMode === "climate" ? "monthly climatology from 19 ERA5 years" : "a condition you picked, not an observation"}.
      </p>
      {fc && (
        <table className="kv small">
          <tbody>
            <tr><th>Forecast air temp / wind</th><td>{fc.temperature_2m[fIdx]} °C / {fc.wind_speed_10m[fIdx]} m/s</td></tr>
            <tr><th>Cloud low / mid / high</th><td>{fc.cloud_cover_low[fIdx]} / {fc.cloud_cover_mid[fIdx]} / {fc.cloud_cover_high[fIdx]} %</td></tr>
            <tr><th>UV index (clear-sky)</th><td>{fc.uv_index[fIdx]} ({fc.uv_index_clear_sky[fIdx]})</td></tr>
            <tr><th>Rain / humidity</th><td>{fc.precipitation[fIdx]} mm / {fc.relative_humidity_2m[fIdx]} %</td></tr>
            <tr><th>Forecast GHI / DNI / DHI</th><td>{fc.shortwave_radiation[fIdx]} / {fc.direct_normal_irradiance[fIdx]} / {fc.diffuse_radiation[fIdx]} W/m²</td></tr>
            <tr><th>Modelled PV per kWp (AC)</th><td>{fc.pv_ac_kw_per_kwp[fIdx].toFixed(3)} kW</td></tr>
          </tbody>
        </table>
      )}
      {ghiMean !== null && pvMean !== null && (
        <p className="small">Climatology for {MONTHS[m - 1]} {Math.floor(hour)}:00: mean GHI {ghiMean.toFixed(0)} W/m², mean modelled PV {pvMean.toFixed(3)} kW per kWp ({cycles?.period[0]}–{cycles?.period[1]} ERA5).</p>
      )}
      {forecastError && <p className="error small">Live weather unavailable: {forecastError}. No substitute values are shown.</p>}
      <p className="small muted">Sun position is astronomical (suncalc), exact for any date. Shadows use building heights from OSM where tagged and an assumed height elsewhere; they affect only this view, never energy estimates. Weather: Open-Meteo (CC BY 4.0).</p>
    </section>
  );
}

export function CyclesChart({ cycles }: { cycles: Cycles }) {
  const hm = cycles.heatmap;
  const max = Math.max(...hm.ac_kw_per_kwp.flat(), 0.001);
  const W = 520, H = 190, L = 34, T = 16, cw = (W - L - 8) / 24, ch = (H - T - 22) / 12;
  const col = (v: number) => { const x = v / max; return `rgb(${Math.round(20 + 225 * x)},${Math.round(40 + 140 * x)},${Math.round(90 - 70 * x)})`; };
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label="Mean modelled PV output by month and local hour">
      <text x={4} y={11} className="chart-title">Mean PV output per kWp by month and local hour (kW, AC)</text>
      {hm.ac_kw_per_kwp.map((row, mi) => row.map((v, h) => <rect key={`${mi}-${h}`} x={L + h * cw} y={T + mi * ch} width={cw + 0.5} height={ch + 0.5} fill={col(v)}><title>{`${MONTHS[mi]} ${h}:00 — ${v.toFixed(3)} kW/kWp`}</title></rect>))}
      {MONTHS.map((n, i) => <text key={n} x={L - 4} y={T + i * ch + ch * 0.75} textAnchor="end" className="chart-lbl">{n}</text>)}
      {[0, 6, 12, 18].map((h) => <text key={h} x={L + h * cw} y={H - 8} className="chart-lbl">{h}:00</text>)}
      <text x={W - 6} y={H - 8} textAnchor="end" className="chart-lbl">peak {max.toFixed(2)} kW</text>
    </svg>
  );
}

export function CloudChart({ cycles }: { cycles: Cycles }) {
  const c = cycles.cloud.monthly_share;
  const W = 520, H = 160, L = 8, bw = (W - L * 2) / 12;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label="Share of daylight hours by cloud class, per month">
      <text x={4} y={11} className="chart-title">Daylight hours by sky class (clear-sky index), by month</text>
      {MONTHS.map((n, i) => {
        let y = H - 20;
        return (
          <g key={n}>
            {([["clear", "#f5b301"], ["partly_cloudy", "#8aa0bf"], ["overcast", "#4a5a78"]] as const).map(([k, color]) => {
              const h = (c[k][i] ?? 0) * (H - 40);
              y -= h;
              return <rect key={k} x={L + i * bw + 3} y={y} width={bw - 6} height={h} fill={color}><title>{`${n} ${k}: ${((c[k][i] ?? 0) * 100).toFixed(0)}%`}</title></rect>;
            })}
            <text x={L + i * bw + bw / 2} y={H - 6} textAnchor="middle" className="chart-lbl">{n}</text>
          </g>
        );
      })}
      <text x={W - 6} y={11} textAnchor="end" className="chart-lbl">amber clear · grey partly · dark overcast</text>
    </svg>
  );
}
