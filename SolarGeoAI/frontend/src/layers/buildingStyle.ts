// Map colour schemes. Every layer is a continuous ramp over one stated quantity (shown as a gradient in the legend).
export type ColorMode = "size" | "suitability" | "potential";

/** Perceptually ordered sequential ramp (dark violet -> red -> amber -> solar yellow), readable on dark and light basemaps. */
export const SEQ = ["#2d1b5e", "#6a2c8a", "#b23a7a", "#e8585a", "#f9963f", "#ffd23f"];
export const NO_DATA = "#475569";

export interface Ramp {
  title: string;
  /** stop values in the quantity's own unit, one per colour */
  stops: number[];
  colors: string[];
  /** labels shown under the gradient: [value, text] */
  ticks: [number, string][];
  log?: boolean;
  note?: string;
}

const ln = (v: number) => Math.log(v);

export const RAMPS: Record<ColorMode, Ramp> = {
  size: {
    title: "Building footprint (m²)",
    stops: [10, 30, 70, 150, 400, 1500].map(ln), colors: SEQ, log: true,
    ticks: [[ln(10), "10"], [ln(70), "70"], [ln(400), "400"], [ln(1500), "1500+"]],
  },
  suitability: {
    title: "Usable roof area (m², screening)",
    stops: [0, 15, 40, 100, 250, 600], colors: SEQ,
    ticks: [[0, "0"], [40, "40"], [250, "250"], [600, "600+"]],
    note: "Grey: not analysed",
  },
  potential: {
    title: "Screening potential per roof (kWp)",
    stops: [0, 2, 5, 10, 20, 40], colors: SEQ,
    ticks: [[0, "0"], [5, "5"], [20, "20"], [40, "40+"]],
    note: "Grey: not analysed",
  },
};

function interp(input: unknown, r: Ramp): unknown[] {
  const e: unknown[] = ["interpolate", ["linear"], input];
  r.stops.forEach((s, i) => e.push(s, r.colors[i]));
  return e;
}

export function fillExpression(mode: ColorMode): unknown {
  if (mode === "size") return interp(["ln", ["max", ["get", "area_m2"], 1]], RAMPS.size);
  if (mode === "suitability") return ["case", ["has", "usable_m2"], interp(["coalesce", ["get", "usable_m2"], 0], RAMPS.suitability), NO_DATA];
  return ["case", ["has", "pot_kwp"], interp(["coalesce", ["get", "pot_kwp"], 0], RAMPS.potential), NO_DATA];
}

/** CSS gradient for a ramp, with stops placed at their value positions. */
export function cssGradient(r: Ramp): string {
  const lo = r.stops[0], hi = r.stops[r.stops.length - 1];
  return `linear-gradient(90deg, ${r.colors.map((c, i) => `${c} ${(((r.stops[i] - lo) / (hi - lo)) * 100).toFixed(1)}%`).join(", ")})`;
}

// Histogram bins for the charts only (a histogram is binned by nature); colours sampled from the same ramp as the map.
export const SIZE_CLASSES = [
  { label: "< 20 m²", color: SEQ[0] },
  { label: "20–50 m²", color: SEQ[1] },
  { label: "50–100 m²", color: SEQ[2] },
  { label: "100–400 m²", color: SEQ[4] },
  { label: "≥ 400 m²", color: SEQ[5] },
] as const;
export const SUITABILITY = [
  { key: "suitable", label: "Suitable (≥ 40 m² usable)", color: SEQ[5] },
  { key: "marginal", label: "Marginal (15–40 m²)", color: SEQ[3] },
  { key: "unsuitable", label: "Unsuitable (< 15 m²)", color: SEQ[1] },
] as const;
