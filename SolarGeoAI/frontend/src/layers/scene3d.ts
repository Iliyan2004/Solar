import { fillExpression, type ColorMode } from "./buildingStyle";
import type maplibregl from "maplibre-gl";
import { metresPerDeg, shadowRing, type Sun } from "../lib/sun";
import type { Scene3D } from "../types/api";

type Ring = number[][];
interface PanelPoly { poly: number[][]; tilt: number; az: number }
interface PvPoly { poly: number[][] }

interface Prepared {
  scene: Scene3D;
  lat: number;
  rings: { ring: Ring; h: number }[];
  panels: PanelPoly[];
  pv: PvPoly[];
}

const SRC_B = "s3-b", SRC_S = "s3-shadow", SRC_P = "s3-p", SRC_V = "s3-v";
let prepared: Prepared | null = null;
let lastSun: Sun | null = null;
let lastCloud: number | null = null;
/** Layer-panel switches applied to the 3D scene (buildings + their shadows, existing PV, optimized panels). */
const vis = { buildings: true, existing: true, panels: true };

const ringOf = (g: { type: string; coordinates: unknown }): Ring | null =>
  g.type === "Polygon" ? ((g.coordinates as Ring[])[0] ?? null) : g.type === "MultiPolygon" ? ((g.coordinates as Ring[][])[0]?.[0] ?? null) : null;

function pointInRing(x: number, y: number, r: Ring): boolean {
  let inside = false;
  for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
    const [xi, yi] = r[i], [xj, yj] = r[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

/** Lift a planar panel outline into 3D: the up-slope edge rises by depth x tan(tilt) above the roof. */
function liftPanel(ring: Ring, tilt: number, az: number, roofH: number, lat: number): number[][] {
  const m = metresPerDeg(lat);
  const cx = ring.slice(0, -1).reduce((s, p) => s + p[0], 0) / (ring.length - 1);
  const cy = ring.slice(0, -1).reduce((s, p) => s + p[1], 0) / (ring.length - 1);
  const a = (az * Math.PI) / 180, sa = Math.sin(a), ca = Math.cos(a), tn = Math.tan((tilt * Math.PI) / 180);
  const u = ring.map((p) => -(((p[0] - cx) * m.x) * sa + ((p[1] - cy) * m.y) * ca));    // metres up-slope (away from the facing direction)
  const umin = Math.min(...u);
  const base = roofH + 0.12;
  return ring.map((p, i) => [p[0], p[1], tilt < 1 ? base : base + (u[i] - umin) * tn]);
}

function prepare(scene: Scene3D): Prepared {
  const feats = scene.buildings.features;
  const first = feats.length ? ringOf(feats[0].geometry) : null;
  const lat = first ? first[0][1] : 33.68;
  const rings: Prepared["rings"] = [];
  const hById = new Map<string, number>();
  for (const f of feats) {
    const r = ringOf(f.geometry);
    if (!r) continue;
    const h = Number((f.properties as { h: number }).h);
    rings.push({ ring: r, h });
    hById.set(String((f.properties as { id: string }).id), h);
  }
  const panels: PanelPoly[] = [];
  for (const f of scene.panels.features) {
    const r = ringOf(f.geometry);
    const p = f.properties as { b: string; t: number; az: number };
    if (!r) continue;
    panels.push({ poly: liftPanel(r, p.t, p.az, hById.get(String(p.b)) ?? 6, lat), tilt: p.t, az: p.az });
  }
  const bbox = rings.map((x) => {
    const xs = x.ring.map((p) => p[0]), ys = x.ring.map((p) => p[1]);
    return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
  });
  const pv: PvPoly[] = [];
  for (const f of scene.existing_pv.features) {
    const r = ringOf(f.geometry);
    if (!r) continue;
    const cx = r.slice(0, -1).reduce((s, p) => s + p[0], 0) / (r.length - 1), cy = r.slice(0, -1).reduce((s, p) => s + p[1], 0) / (r.length - 1);
    let h = 0;                                      // ground-mounted (or building not in the scene): flat on the ground
    for (let i = 0; i < rings.length; i++) {
      const b = bbox[i];
      if (cx >= b[0] && cx <= b[2] && cy >= b[1] && cy <= b[3] && pointInRing(cx, cy, rings[i].ring)) { h = rings[i].h; break; }
    }
    pv.push({ poly: r.map((p) => [p[0], p[1], h + 0.2]) });
  }
  return { scene, lat, rings, panels, pv };
}

/** A tilted panel as N stacked strips along its slope (fill-extrusion cannot tilt a face, so the slope is stepped). */
function panelStrips(poly: number[][], tilt: number, az: number, N = 4): GeoJSON.Feature[] {
  const pts = poly.slice(0, -1);
  if (pts.length !== 4 || tilt < 1) {
    const z = Math.min(...pts.map((p) => p[2]));
    return [{ type: "Feature", properties: { b: z, h: z + 0.06, t: tilt, az }, geometry: { type: "Polygon", coordinates: [poly.map((p) => [p[0], p[1]])] } }];
  }
  const zmin = Math.min(...pts.map((p) => p[2])), zmax = Math.max(...pts.map((p) => p[2]));
  const order = pts.map((p, i) => ({ p, i })).sort((a, b) => a.p[2] - b.p[2]);
  const low = order.slice(0, 2).map((o) => o.i).sort((a, b) => a - b), high = order.slice(2).map((o) => o.i);
  // pair each low corner with the adjacent high corner
  const adj = (i: number, j: number) => Math.abs(i - j) === 1 || Math.abs(i - j) === 3;
  const L0 = pts[low[0]], L1 = pts[low[1]];
  const H0 = pts[high.find((h) => adj(h, low[0]))!], H1 = pts[high.find((h) => adj(h, low[1]))!];
  const lerp = (a: number[], b: number[], t: number) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
  const rise = zmax - zmin, out: GeoJSON.Feature[] = [];
  for (let k = 0; k < N; k++) {
    const t0 = k / N, t1 = (k + 1) / N;
    const ring = [lerp(L0, H0, t0), lerp(L1, H1, t0), lerp(L1, H1, t1), lerp(L0, H0, t1)];
    ring.push(ring[0]);
    const b = zmin + rise * t0;
    out.push({ type: "Feature", properties: { b, h: b + Math.max(rise / N, 0.05), t: tilt, az }, geometry: { type: "Polygon", coordinates: [ring] } });
  }
  return out;
}


export function enter3d(map: maplibregl.Map, scene: Scene3D, mode: ColorMode = "size"): void {
  leave3d(map, false);
  prepared = prepare(scene);
  map.addSource(SRC_B, { type: "geojson", data: scene.buildings as never });
  map.addSource(SRC_S, { type: "geojson", data: { type: "FeatureCollection", features: [] } as never });
  map.addLayer({ id: "s3-shadow", type: "fill", source: SRC_S, layout: { visibility: vis.buildings ? "visible" : "none" }, paint: { "fill-color": "#04070f", "fill-opacity": 0.4 } });
  map.addLayer({
    id: "s3-bld", type: "fill-extrusion", source: SRC_B, layout: { visibility: vis.buildings ? "visible" : "none" },
    paint: { "fill-extrusion-color": fillExpression(mode) as never, "fill-extrusion-height": ["get", "h"] as never, "fill-extrusion-base": 0, "fill-extrusion-opacity": 0.96, "fill-extrusion-vertical-gradient": true },
  });
  // Panels and existing PV are native fill-extrusions (same depth buffer as the buildings, so they sit on the roofs correctly).
  const strips = prepared.panels.flatMap((p) => panelStrips(p.poly, p.tilt, p.az));
  const slabs = prepared.pv.map((p) => {
    const z = p.poly[0][2];
    return { type: "Feature", properties: { b: z - 0.05, h: z + 0.12 }, geometry: { type: "Polygon", coordinates: [p.poly.map((q) => [q[0], q[1]])] } } as GeoJSON.Feature;
  });
  map.addSource(SRC_P, { type: "geojson", data: { type: "FeatureCollection", features: strips } as never });
  map.addSource(SRC_V, { type: "geojson", data: { type: "FeatureCollection", features: slabs } as never });
  map.addLayer({ id: "s3-pv", type: "fill-extrusion", source: SRC_V, layout: { visibility: vis.existing ? "visible" : "none" },
    paint: { "fill-extrusion-color": "#ff6b1a", "fill-extrusion-base": ["get", "b"] as never, "fill-extrusion-height": ["get", "h"] as never, "fill-extrusion-opacity": 1 } });
  map.addLayer({ id: "s3-panels", type: "fill-extrusion", source: SRC_P, layout: { visibility: vis.panels ? "visible" : "none" },
    paint: { "fill-extrusion-color": "#1c3a6e", "fill-extrusion-base": ["get", "b"] as never, "fill-extrusion-height": ["get", "h"] as never, "fill-extrusion-opacity": 1 } });
  if (import.meta.env.DEV) (window as unknown as { __s3: unknown }).__s3 = { strips: strips.length, slabs: slabs.length };
  if (map.setMaxPitch) map.setMaxPitch(80);
  map.easeTo({ pitch: 62, bearing: -18, duration: 900 });
  updateSun3d(map, lastSun, lastCloud ?? 0);
}

export function leave3d(map: maplibregl.Map, resetCamera = true): void {
  for (const id of ["s3-panels", "s3-pv", "s3-bld", "s3-shadow"]) if (map.getLayer(id)) map.removeLayer(id);
  for (const id of [SRC_B, SRC_S, SRC_P, SRC_V]) if (map.getSource(id)) map.removeSource(id);
  prepared = null;
  for (const id of ["osm", "satellite"]) if (map.getLayer(id)) map.setPaintProperty(id, "raster-brightness-max", 1);
  try { map.setLight({ anchor: "viewport", position: [1.15, 210, 30], intensity: 0.5, color: "#ffffff" }); } catch { /* style without light */ }
  if (resetCamera && map.getPitch() > 0) map.easeTo({ pitch: 0, bearing: 0, duration: 700 });
}

/** Whole extruded buildings (walls and roofs) take the active colour ramp; selection and planner highlights override it. */
export function highlight3d(map: maplibregl.Map, ids: string[], selected: string | null, mode: ColorMode = "size"): void {
  if (!map.getLayer("s3-bld")) return;
  const hl = ids.length ? ids : ["__none__"];
  map.setPaintProperty("s3-bld", "fill-extrusion-color", [
    "case", ["==", ["get", "id"], selected ?? ""], "#ffffff", ["in", ["get", "id"], ["literal", hl]], "#38bdf8", fillExpression(mode),
  ] as never);
}

/** Apply sun position and cloud cover: light direction, ground shadows, sky, basemap brightness and the panel colours. */
export function updateSun3d(map: maplibregl.Map, sun: Sun | null, cloudPct: number): void {
  lastSun = sun;
  lastCloud = cloudPct;
  if (!prepared) return;
  const alt = sun?.alt ?? 0;
  const day = Math.max(0, Math.min(1, (alt + 4) / 14));            // 0 at night, 1 once the sun is >10 degrees up
  const cloud = Math.max(0, Math.min(100, cloudPct)) / 100;
  try {
    map.setLight({
      anchor: "map", position: [1.4, sun ? sun.az : 180, Math.max(8, 90 - Math.max(alt, 0))],
      color: alt < 12 ? "#ffd9a8" : "#ffffff", intensity: 0.12 + 0.55 * day * (1 - 0.5 * cloud),
    });
  } catch { /* light not supported by this style */ }
  const bright = 0.22 + 0.78 * day * (1 - 0.25 * cloud);
  for (const id of ["osm", "satellite"]) if (map.getLayer(id)) map.setPaintProperty(id, "raster-brightness-max", bright);
  const m = map as unknown as { setSky?: (s: Record<string, unknown>) => void };
  try {
    m.setSky?.({
      "sky-color": day > 0.5 ? (cloud > 0.6 ? "#9fb4c8" : "#6db3f2") : alt > -6 ? "#f08a5d" : "#070b1a",
      "horizon-color": day > 0.5 ? "#dbe9f6" : alt > -6 ? "#ffb27d" : "#101a33",
      "fog-color": "#cfd8e6", "sky-horizon-blend": 0.6, "horizon-fog-blend": 0.5, "fog-ground-blend": 0.2,
    });
  } catch { /* sky not supported */ }
  const src = map.getSource(SRC_S) as maplibregl.GeoJSONSource | undefined;
  if (src) {
    const feats = [];
    if (sun && alt > 1) {
      for (const b of prepared.rings) {
        const r = shadowRing(b.ring, b.h, sun, prepared.lat);
        if (r) feats.push({ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [r] } });
      }
    }
    src.setData({ type: "FeatureCollection", features: feats } as never);
    // Direct-beam share: clouds soften and lighten shadows.
    if (map.getLayer("s3-shadow")) map.setPaintProperty("s3-shadow", "fill-opacity", 0.42 * (1 - 0.8 * cloud) * Math.min(1, alt / 12));
  }
  if (map.getLayer("s3-panels")) {
    if (!sun || alt <= 0) {
      map.setPaintProperty("s3-panels", "fill-extrusion-color", "#1c2c4e");
    } else {
      // cos(incidence) = sin(alt) cos(tilt) + cos(alt) sin(tilt) cos(az_sun - az_panel); clouds soften the bright end.
      const D = Math.PI / 180, sa = Math.sin(alt * D), ca = Math.cos(alt * D), k = 1 - 0.6 * (Math.max(0, Math.min(100, cloudPct)) / 100);
      const cosInc: unknown = ["max", 0, ["+", ["*", sa, ["cos", ["*", ["get", "t"], D]]],
        ["*", ca, ["*", ["sin", ["*", ["get", "t"], D]], ["cos", ["*", ["-", sun.az, ["get", "az"]], D]]]]]];
      map.setPaintProperty("s3-panels", "fill-extrusion-color", ["interpolate", ["linear"], ["min", 1, ["+", 0.18, ["*", k, cosInc]]],
        0.18, "#18366e", 0.6, "#3f74c4", 1, "#a9d4ff"] as never);
    }
  }
}


/** Apply the Layers-panel switches to the 3D scene. */
export function set3dVisibility(map: maplibregl.Map, v: Partial<typeof vis>): void {
  Object.assign(vis, v);
  for (const id of ["s3-bld", "s3-shadow"]) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", vis.buildings ? "visible" : "none");
  if (map.getLayer("s3-pv")) map.setLayoutProperty("s3-pv", "visibility", vis.existing ? "visible" : "none");
  if (map.getLayer("s3-panels")) map.setLayoutProperty("s3-panels", "visibility", vis.panels ? "visible" : "none");
}
