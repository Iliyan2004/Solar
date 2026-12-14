import SunCalc from "suncalc";

/** Pakistan Standard Time is UTC+5 all year (no daylight saving). */
export const PKT_OFFSET_H = 5;

export interface Sun {
  az: number;   // compass azimuth, degrees clockwise from north
  alt: number;  // altitude above the horizon, degrees (negative = below)
}

/** Local PKT calendar date (y, m 1-12, d) and decimal hour -> UTC Date. */
export function pktToUtc(y: number, m: number, d: number, hour: number): Date {
  return new Date(Date.UTC(y, m - 1, d, 0, 0, 0) + (hour - PKT_OFFSET_H) * 3600_000);
}

export function dayOfYearToMD(y: number, doy: number): { m: number; d: number } {
  const dt = new Date(Date.UTC(y, 0, doy));
  return { m: dt.getUTCMonth() + 1, d: dt.getUTCDate() };
}

export function doyOf(y: number, m: number, d: number): number {
  return Math.round((Date.UTC(y, m - 1, d) - Date.UTC(y, 0, 0)) / 86400_000);
}

export function nowPkt(): { y: number; m: number; d: number; hour: number } {
  const t = new Date(Date.now() + PKT_OFFSET_H * 3600_000);
  return { y: t.getUTCFullYear(), m: t.getUTCMonth() + 1, d: t.getUTCDate(), hour: t.getUTCHours() + t.getUTCMinutes() / 60 };
}

export function sunAt(lat: number, lon: number, when: Date): Sun {
  const p = SunCalc.getPosition(when, lat, lon);
  return { az: ((p.azimuth * 180) / Math.PI + 180 + 360) % 360, alt: (p.altitude * 180) / Math.PI };
}

export function sunTimes(lat: number, lon: number, y: number, m: number, d: number) {
  const noon = pktToUtc(y, m, d, 12);
  const t = SunCalc.getTimes(noon, lat, lon);
  const loc = (x: Date) => (Number.isNaN(x.getTime()) ? null : ((x.getUTCHours() + PKT_OFFSET_H) % 24) + x.getUTCMinutes() / 60);
  return { sunrise: loc(t.sunrise), sunset: loc(t.sunset), solarNoon: loc(t.solarNoon), dawn: loc(t.dawn), dusk: loc(t.dusk) };
}

export function fmtHour(h: number | null): string {
  if (h === null || Number.isNaN(h)) return "—";
  const hh = Math.floor(h), mm = Math.round((h - hh) * 60);
  return `${String((hh + (mm === 60 ? 1 : 0)) % 24).padStart(2, "0")}:${String(mm % 60).padStart(2, "0")}`;
}

/** Sun track across one local day, every 10 minutes, while the sun is above -3 degrees. */
export function sunPath(lat: number, lon: number, y: number, m: number, d: number): { hour: number; az: number; alt: number }[] {
  const out: { hour: number; az: number; alt: number }[] = [];
  for (let h = 0; h < 24; h += 1 / 6) {
    const s = sunAt(lat, lon, pktToUtc(y, m, d, h));
    if (s.alt > -3) out.push({ hour: h, ...s });
  }
  return out;
}

/** Cosine of the angle between the sun and the panel normal (0 when the sun is behind the panel or below the horizon). */
export function cosIncidence(tiltDeg: number, panelAzDeg: number, sun: Sun): number {
  if (sun.alt <= 0) return 0;
  const t = (tiltDeg * Math.PI) / 180, a = (sun.alt * Math.PI) / 180, d = ((sun.az - panelAzDeg) * Math.PI) / 180;
  return Math.max(0, Math.sin(a) * Math.cos(t) + Math.cos(a) * Math.sin(t) * Math.cos(d));
}

/** Metres per degree at a latitude. */
export function metresPerDeg(lat: number): { x: number; y: number } {
  return { x: 111_320 * Math.cos((lat * Math.PI) / 180), y: 110_540 };
}

type Pt = [number, number];

function hull(points: Pt[]): Pt[] {
  const p = [...points].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const cross = (o: Pt, a: Pt, b: Pt) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lo: Pt[] = [];
  for (const q of p) { while (lo.length >= 2 && cross(lo[lo.length - 2], lo[lo.length - 1], q) <= 0) lo.pop(); lo.push(q); }
  const up: Pt[] = [];
  for (const q of [...p].reverse()) { while (up.length >= 2 && cross(up[up.length - 2], up[up.length - 1], q) <= 0) up.pop(); up.push(q); }
  lo.pop(); up.pop();
  return [...lo, ...up];
}

/**
 * Ground shadow of a prism of height h: convex hull of the footprint and the footprint shifted away from the sun by h / tan(altitude).
 * Exact for convex footprints, a slight over-estimate for concave ones. Shadow length is capped (very low sun) at 12 x height.
 */
export function shadowRing(ring: number[][], h: number, sun: Sun, lat: number): Pt[] | null {
  if (sun.alt <= 1) return null;
  const len = Math.min(h / Math.tan((sun.alt * Math.PI) / 180), 12 * h);
  const m = metresPerDeg(lat);
  const a = (sun.az * Math.PI) / 180;
  const dLon = (-Math.sin(a) * len) / m.x, dLat = (-Math.cos(a) * len) / m.y;
  const pts: Pt[] = [];
  for (const [x, y] of ring.slice(0, -1)) { pts.push([x, y], [x + dLon, y + dLat]); }
  const h2 = hull(pts);
  return h2.length >= 3 ? [...h2, h2[0]] : null;
}
