import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import { TerraDraw, TerraDrawPolygonMode, TerraDrawSelectMode } from "terra-draw";
import { TerraDrawMapLibreGLAdapter } from "terra-draw-maplibre-gl-adapter";
import { fillExpression, type ColorMode } from "../layers/buildingStyle";
import { enter3d, highlight3d, leave3d, set3dVisibility, updateSun3d } from "../layers/scene3d";
import type { Sun } from "../lib/sun";
import type { FeatureCollection, Geometry, Scene3D } from "../types/api";

export type Basemap = "osm" | "satellite";

export interface MapHandle {
  startDraw(): void;
  clearDraw(): void;
  flyToBounds(b: [number, number, number, number]): void;
  fitGeometry(g: Geometry): void;
}

interface Props {
  basemap: Basemap;
  theme: "dark" | "light";
  /** Thesis inventory grid (500 m cells): capacity density, Gi* hot spots or PV/demand ratio. */
  invLayer?: "none" | "density" | "hotspots" | "grid";
  showBuildings: boolean;
  showExisting: boolean;
  showRegionPv: boolean;
  showPanels: boolean;
  showFlagged: boolean;
  flaggedVersion: string;
  panelsVersion: string;
  showRegion: boolean;
  colorMode: ColorMode;
  aoiId: number | null;
  tilesVersion: string;
  selectedBuildingId: string | null;
  regionGeoJson: FeatureCollection | null;
  detections: FeatureCollection | null;
  scene: Scene3D | null;
  sun: Sun | null;
  cloudPct: number;
  highlightIds: string[];
  onPolygon(geometry: Geometry | null): void;
  onSelectBuilding(id: string | null): void;
}

const OSM_ATTR = "© OpenStreetMap contributors (ODbL)";
const ESRI_ATTR = "Imagery © Esri, Maxar, Earthstar Geographics and the GIS User Community. Visual reference only";
// A public Mapbox token (pk.*) is meant for browser use; set it in frontend/.env.local (gitignored), never in code.
const MAPBOX_TOKEN = (import.meta.env.VITE_MAPBOX_TOKEN as string | undefined)?.trim() || "";

const style: maplibregl.StyleSpecification = {
  version: 8,
  sources: {
    osm: MAPBOX_TOKEN
      ? {
          type: "raster",
          tiles: [`https://api.mapbox.com/styles/v1/mapbox/streets-v12/tiles/256/{z}/{x}/{y}?access_token=${MAPBOX_TOKEN}`],
          tileSize: 256,
          maxzoom: 22,
          attribution: "© Mapbox © OpenStreetMap contributors",
        }
      : { type: "raster", tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"], tileSize: 256, maxzoom: 19, attribution: OSM_ATTR },
    satellite: MAPBOX_TOKEN
      ? {
          type: "raster",
          tiles: [`https://api.mapbox.com/styles/v1/mapbox/satellite-streets-v12/tiles/256/{z}/{x}/{y}?access_token=${MAPBOX_TOKEN}`],
          tileSize: 256,
          maxzoom: 22,
          attribution: "© Mapbox © OpenStreetMap contributors © Maxar. Visual reference only",
        }
      : {
          type: "raster",
          tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
          tileSize: 256,
          maxzoom: 19,
          attribution: ESRI_ATTR,
        },
    dark: MAPBOX_TOKEN
      ? {
          type: "raster",
          tiles: [`https://api.mapbox.com/styles/v1/mapbox/dark-v11/tiles/256/{z}/{x}/{y}@2x?access_token=${MAPBOX_TOKEN}`],
          tileSize: 256,
          maxzoom: 22,
          attribution: "© Mapbox © OpenStreetMap contributors",
        }
      : {
          type: "raster",
          tiles: ["a", "b", "c"].map((s) => `https://${s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png`),
          tileSize: 256,
          maxzoom: 20,
          attribution: "© CARTO © OpenStreetMap contributors",
        },
  },
  layers: [
    { id: "osm", type: "raster", source: "osm" },
    { id: "dark", type: "raster", source: "dark", layout: { visibility: "none" }, paint: { "raster-saturation": -0.3 } },
    { id: "satellite", type: "raster", source: "satellite", layout: { visibility: "none" } },
  ],
};

const EMPTY = { type: "FeatureCollection", features: [] } as never;

function esc(v: unknown): string {
  return String(v).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c] as string);
}

const MapView = forwardRef<MapHandle, Props>(function MapView(props, ref) {
  const el = useRef<HTMLDivElement>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const drawRef = useRef<TerraDraw | null>(null);
  const readyRef = useRef(false);
  const cb = useRef(props);
  cb.current = props;

  useEffect(() => {
    if (!el.current) return;
    const map = new maplibregl.Map({ container: el.current, style, center: [73.03, 33.68], zoom: 11, maxZoom: 21, attributionControl: { compact: true } });
    mapRef.current = map;
    if (import.meta.env.DEV) (window as unknown as { __map: maplibregl.Map }).__map = map;
    map.addControl(new maplibregl.NavigationControl({ visualizePitch: false }), "top-left");
    map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
    // The map is full-bleed behind floating glass panels: pad the camera so the visible gap is the map's centre.
    const fitPadding = () => {
      const W = window.innerWidth, H = window.innerHeight;
      const r = (sel: string) => document.querySelector(sel)?.getBoundingClientRect();
      const L = r(".app > .left"), R = r(".app > .right"), T = r(".app > .topbar"), B = r(".app > .bottom");
      const pad = {
        left: L && L.width > 0 && L.right < W * 0.6 ? L.right : 0,
        right: R && R.width > 40 && R.left > W * 0.4 ? W - R.left : 0,
        top: T ? Math.min(T.bottom, H * 0.3) : 0,
        bottom: B && B.height > 10 && B.top > H * 0.4 && B.top < H ? H - B.top : 0,
      };
      // MapLibre rejects negative or fractional-NaN insets (a hidden dock can report a negative edge).
      const clean = (v: number) => (Number.isFinite(v) ? Math.max(0, Math.round(v)) : 0);
      map.setPadding({ top: clean(pad.top), bottom: clean(pad.bottom), left: clean(pad.left), right: clean(pad.right) });
    };
    const ro = new ResizeObserver(fitPadding);
    document.querySelectorAll(".app > .left, .app > .right, .app > .topbar, .app > .bottom").forEach((n) => ro.observe(n));
    window.addEventListener("resize", fitPadding);
    map.once("load", fitPadding);
    map.once("remove", () => { ro.disconnect(); window.removeEventListener("resize", fitPadding); });

    map.on("load", () => {
      const draw = new TerraDraw({
        adapter: new TerraDrawMapLibreGLAdapter({ map }),
        modes: [
          new TerraDrawPolygonMode({ styles: { fillColor: "#f5b301", fillOpacity: 0.1, outlineColor: "#f5b301", outlineWidth: 2 } }),
          new TerraDrawSelectMode({
            flags: { polygon: { feature: { draggable: true, coordinates: { midpoints: true, draggable: true, deletable: true } } } },
            styles: { selectedPolygonColor: "#f5b301", selectedPolygonFillOpacity: 0.1, selectedPolygonOutlineColor: "#f5b301" },
          }),
        ],
      });
      draw.start();
      drawRef.current = draw;
      const emit = () => {
        const snap = draw.getSnapshot().filter((f) => f.geometry.type === "Polygon");
        cb.current.onPolygon(snap.length ? (snap[snap.length - 1].geometry as Geometry) : null);
      };
      draw.on("finish", (id, ctx) => {
        if (ctx.mode === "polygon") {
          draw.setMode("select");
          draw.selectFeature(id);
        }
        emit();
      });
      draw.on("change", (_ids, type) => {
        if (type === "update") emit();
      });

      map.addSource("region", { type: "geojson", data: EMPTY });
      map.addLayer({ id: "region-line", type: "line", source: "region", paint: { "line-color": "#f5b301", "line-width": 1.5, "line-dasharray": [3, 2] } });
      map.addSource("pv", { type: "geojson", data: EMPTY });
      readyRef.current = true;
      syncAll();
      syncInv();
    });

    map.on("click", (e) => {
      if (drawRef.current?.getMode() === "polygon") return;
      const rp = map.getLayer("pvregion-fill") && cb.current.showRegionPv ? map.queryRenderedFeatures(e.point, { layers: ["pvregion-fill"] })[0] : undefined;
      if (rp) {
        const q = rp.properties ?? {};
        new maplibregl.Popup({ maxWidth: "260px" }).setLngLat(e.lngLat).setHTML(
          `<div class="popup"><b>Hand-mapped PV (OpenStreetMap)</b><br/>Outline ${Math.round(Number(q.area_m2)).toLocaleString("en-US")} m²<br/>Placement: ${esc(q.placement)}` +
            `<br/><span class="muted">Human-traced; may be a roof or site outline.</span></div>`).addTo(map);
        return;
      }
      const pv = map.getLayer("pv-fill") ? map.queryRenderedFeatures(e.point, { layers: ["pv-fill"] })[0] : undefined;
      if (pv) {
        const p = pv.properties ?? {};
        new maplibregl.Popup({ closeButton: true, maxWidth: "290px" })
          .setLngLat(e.lngLat)
          .setHTML(
            `<div class="popup"><b>Hand-mapped PV (OpenStreetMap)</b><br/>Outline area ${Math.round(Number(p.area_m2)).toLocaleString("en-US")} m²` +
              `<br/>Status: ${esc(p.verification_status)} (human-traced)` +
              `${p.operator ? `<br/>Operator: ${esc(p.operator)}` : ""}` +
              `<br/><span class="muted">${esc(p.note)}</span></div>`,
          )
          .addTo(map);
        return;
      }
      if (map.getLayer("s3-bld")) {
        const g = map.queryRenderedFeatures(e.point, { layers: ["s3-bld"] })[0];
        cb.current.onSelectBuilding(g ? (g.properties?.id as string) : null);
        return;
      }
      if (!map.getLayer("buildings-fill")) return;
      const f = map.queryRenderedFeatures(e.point, { layers: ["buildings-fill"] })[0];
      cb.current.onSelectBuilding(f ? (f.properties?.building_id as string) : null);
    });
    map.on("mousemove", (e) => {
      const layers = ["buildings-fill", "pv-fill", "pvregion-fill"].filter((l) => map.getLayer(l));
      const hit = layers.length ? map.queryRenderedFeatures(e.point, { layers }).length > 0 : false;
      map.getCanvas().style.cursor = hit && drawRef.current?.getMode() !== "polygon" ? "pointer" : "";
    });
    return () => {
      drawRef.current?.stop();
      map.remove();
      mapRef.current = null;
      readyRef.current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useImperativeHandle(ref, () => ({
    startDraw() {
      const d = drawRef.current;
      if (!d) return;
      d.clear();
      d.setMode("polygon");
      cb.current.onPolygon(null);
    },
    clearDraw() {
      drawRef.current?.clear();
      drawRef.current?.setMode("static");
      cb.current.onPolygon(null);
    },
    flyToBounds(b) {
      mapRef.current?.fitBounds([[b[0], b[1]], [b[2], b[3]]], { padding: 60, maxZoom: 18, duration: 800 });
    },
    fitGeometry(g) {
      const ring = (g as { coordinates: number[][][] }).coordinates[0];
      const xs = ring.map((p) => p[0]);
      const ys = ring.map((p) => p[1]);
      mapRef.current?.fitBounds([[Math.min(...xs), Math.min(...ys)], [Math.max(...xs), Math.max(...ys)]], { padding: 80, maxZoom: 18, duration: 800 });
    },
  }));

  function syncAll() {
    const map = mapRef.current;
    if (!map || !readyRef.current) return;
    const p = cb.current;
    const dark = p.theme === "dark";
    map.setLayoutProperty("osm", "visibility", p.basemap === "osm" && !dark ? "visible" : "none");
    map.setLayoutProperty("dark", "visibility", p.basemap === "osm" && dark ? "visible" : "none");
    map.setLayoutProperty("satellite", "visibility", p.basemap === "satellite" ? "visible" : "none");
    map.setLayoutProperty("region-line", "visibility", p.showRegion ? "visible" : "none");
    if (p.regionGeoJson) (map.getSource("region") as maplibregl.GeoJSONSource).setData(p.regionGeoJson as never);

    for (const id of ["flag-line", "flag-fill", "panels-line", "panels-fill", "pvregion-line", "pvregion-fill", "pv-line", "pv-fill", "buildings-selected", "buildings-line", "buildings-fill"]) if (map.getLayer(id)) map.removeLayer(id);
    if (map.getSource("buildings")) map.removeSource("buildings");
    if (map.getSource("pvregion")) map.removeSource("pvregion");
    if (map.getSource("panels")) map.removeSource("panels");
    if (map.getSource("flagged")) map.removeSource("flagged");
    const vis = p.showBuildings ? "visible" : "none";
    if (p.aoiId !== null) {
      map.addSource("buildings", {
        type: "vector",
        tiles: [`${window.location.origin}/api/tiles/aoi/${p.aoiId}/{z}/{x}/{y}.pbf?v=${encodeURIComponent(p.tilesVersion)}`],
        minzoom: 10,
        maxzoom: 18,
      });
      map.addLayer({
        id: "buildings-fill", type: "fill", source: "buildings", "source-layer": "buildings", layout: { visibility: vis },
        paint: { "fill-color": fillExpression(p.colorMode) as never, "fill-opacity": 0.66 },
      });
      map.addLayer({
        id: "buildings-line", type: "line", source: "buildings", "source-layer": "buildings", layout: { visibility: vis },
        paint: { "line-color": "#0b1220", "line-width": ["interpolate", ["linear"], ["zoom"], 13, 0.2, 18, 0.9] as never, "line-opacity": 0.8 },
      });
      map.addLayer({
        id: "buildings-selected", type: "line", source: "buildings", "source-layer": "buildings", layout: { visibility: vis },
        filter: ["==", ["get", "building_id"], p.selectedBuildingId ?? ""],
        paint: { "line-color": "#ffffff", "line-width": 3 },
      });
    }
    (map.getSource("pv") as maplibregl.GeoJSONSource).setData((p.detections ?? EMPTY) as never);
    const pvVis = p.showExisting ? "visible" : "none";
    map.addLayer({ id: "pv-fill", type: "fill", source: "pv", layout: { visibility: pvVis }, paint: { "fill-color": "#ff6b1a", "fill-opacity": 0.55 } });
    map.addLayer({ id: "pv-line", type: "line", source: "pv", layout: { visibility: pvVis }, paint: { "line-color": "#ffd9a8", "line-width": 1.2 } });
    // Region-wide hand-mapped PV (all of Islamabad), coloured by rooftop/ground placement.
    // Layers are only drawn inside the drawn area: with no area there is nothing to show.
    map.addSource("pvregion", { type: "vector", tiles: [`${window.location.origin}/api/tiles/pv/{z}/{x}/{y}.pbf?aoi=${p.aoiId ?? -1}`], minzoom: 8, maxzoom: 17 });
    const rv = p.showRegionPv ? "visible" : "none";
    map.addLayer({
      id: "pvregion-fill", type: "fill", source: "pvregion", "source-layer": "pv", layout: { visibility: rv },
      paint: { "fill-color": ["match", ["get", "placement"], "rooftop", "#ff6b1a", "ground", "#4ade80", "uncertain", "#f5e663", "#9aa7bd"] as never, "fill-opacity": 0.75 },
    });
    if (p.aoiId !== null && p.panelsVersion) {
      map.addSource("panels", {
        type: "vector", tiles: [`${window.location.origin}/api/tiles/panels/${p.aoiId}/{z}/{x}/{y}.pbf?v=${encodeURIComponent(p.panelsVersion)}`], minzoom: 14, maxzoom: 20,
      });
      const pv2 = p.showPanels ? "visible" : "none";
      // Colour = the module's own orientation: flat blue, south amber, east green, west violet, other grey.
      map.addLayer({
        id: "panels-fill", type: "fill", source: "panels", "source-layer": "panels", layout: { visibility: pv2 },
        paint: {
          "fill-color": ["case", ["<", ["get", "tilt"], 1], "#38bdf8", ["interpolate", ["linear"], ["get", "az"], 90, "#4ade80", 180, "#ffd23f", 270, "#c084fc"]] as never,
          "fill-opacity": 0.92,
        },
      });
      map.addLayer({ id: "panels-line", type: "line", source: "panels", "source-layer": "panels", layout: { visibility: pv2 }, paint: { "line-color": "#0b1220", "line-width": 0.4 } });
    }
    if (p.aoiId !== null && p.flaggedVersion) {
      map.addSource("flagged", { type: "vector", tiles: [`${window.location.origin}/api/tiles/flagged/${p.aoiId}/{z}/{x}/{y}.pbf?v=${encodeURIComponent(p.flaggedVersion)}`], minzoom: 12, maxzoom: 18 });
      const fv = p.showFlagged ? "visible" : "none";
      map.addLayer({ id: "flag-fill", type: "fill", source: "flagged", "source-layer": "flagged", layout: { visibility: fv },
        paint: { "fill-color": ["case", ["==", ["get", "osm_mapped"], true], "#4ade80", "#e879f9"] as never, "fill-opacity": 0.5 } });
      map.addLayer({ id: "flag-line", type: "line", source: "flagged", "source-layer": "flagged", layout: { visibility: fv }, paint: { "line-color": "#ffffff", "line-width": 0.8 } });
    }
    map.addLayer({
      id: "pvregion-line", type: "line", source: "pvregion", "source-layer": "pv", layout: { visibility: rv },
      paint: { "line-color": "#fff", "line-width": ["interpolate", ["linear"], ["zoom"], 9, 0.3, 17, 1] as never, "line-opacity": 0.8 },
    });
  }

  function hide2dUnder3d() {
    const map = mapRef.current;
    if (!map || !cb.current.scene) return;
    for (const id of ["buildings-fill", "buildings-line", "buildings-selected", "panels-fill", "panels-line", "pv-fill", "pv-line"]) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", "none");
  }

  /** Continuous inventory surface, clipped server-side to the drawn area (nothing is shown outside it). */
  const invReq = useRef(0);
  function syncInv() {
    const map = mapRef.current;
    if (!map || !readyRef.current) return;
    const mode = cb.current.invLayer ?? "none";
    const aoi = cb.current.aoiId;
    const req = ++invReq.current;
    const drop = () => { if (map.getLayer("inv-surface")) map.removeLayer("inv-surface"); if (map.getSource("inv")) map.removeSource("inv"); };
    if (mode === "none" || aoi === null) { drop(); return; }
    fetch(`/api/inventory/surface/${mode}.json?aoi=${aoi}`).then((r) => (r.ok ? r.json() : null)).then((m) => {
      if (req !== invReq.current || !mapRef.current) return;
      drop();
      if (!m) return;
      map.addSource("inv", { type: "image", url: `/api/inventory/surface/${mode}.png?aoi=${aoi}&t=${Date.now()}`, coordinates: m.coordinates });
      map.addLayer({ id: "inv-surface", type: "raster", source: "inv", paint: { "raster-opacity": 0.9, "raster-resampling": "linear", "raster-fade-duration": 300 } },
                   map.getLayer("region-line") ? "region-line" : undefined);
    }).catch(() => undefined);
  }
  useEffect(syncInv, [props.invLayer, props.aoiId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { syncAll(); hide2dUnder3d(); }, [props.theme, props.basemap,props.showBuildings, props.showExisting, props.showRegionPv, props.showPanels, props.showFlagged, props.flaggedVersion, props.panelsVersion, props.showRegion, props.aoiId, props.tilesVersion, props.regionGeoJson, props.detections]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const map = mapRef.current;
    if (map && readyRef.current && map.getLayer("buildings-fill")) map.setPaintProperty("buildings-fill", "fill-color", fillExpression(props.colorMode) as never);
  }, [props.colorMode]);

  useEffect(() => {
    const map = mapRef.current;
    if (map && readyRef.current && map.getLayer("buildings-selected")) {
      map.setFilter("buildings-selected", ["==", ["get", "building_id"], props.selectedBuildingId ?? ""]);
    }
  }, [props.selectedBuildingId]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !readyRef.current) return;
    if (props.scene) {
      set3dVisibility(map, { buildings: props.showBuildings, existing: props.showExisting, panels: props.showPanels });
      enter3d(map, props.scene, props.colorMode);
      for (const id of ["buildings-fill", "buildings-line", "buildings-selected", "panels-fill", "panels-line", "pv-fill", "pv-line"]) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", "none");
    } else {
      leave3d(map);
      syncAll();
    }
  }, [props.scene]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const map = mapRef.current;
    if (map && readyRef.current) set3dVisibility(map, { buildings: props.showBuildings, existing: props.showExisting, panels: props.showPanels });
  }, [props.showBuildings, props.showExisting, props.showPanels]);

  useEffect(() => {
    const map = mapRef.current;
    if (map && readyRef.current && props.scene) updateSun3d(map, props.sun, props.cloudPct);
  }, [props.sun, props.cloudPct, props.scene]);

  useEffect(() => {
    const map = mapRef.current;
    if (map && readyRef.current && props.scene) highlight3d(map, props.highlightIds, props.selectedBuildingId, props.colorMode);
  }, [props.highlightIds, props.selectedBuildingId, props.scene, props.colorMode]);

  return <div ref={el} className="map" data-testid="map" />;
});

export default MapView;
