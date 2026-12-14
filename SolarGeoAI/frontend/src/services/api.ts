import type { DetectionSummary, Cycles, Forecast, PlanRequest, Preset, Recommendation, Scene3D, OptParams, OptSummary, Answers, AOI, BuildingDetail, BuildingStats, ExistingResult, FeatureCollection, GeocodeHit, Geometry, Job, Metric, ResourceInfo, RoofParams, RoofResult } from "../types/api";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`/api${path}`, { headers: { "Content-Type": "application/json" }, ...init });
  if (!r.ok) {
    let detail = r.statusText;
    try {
      const j = await r.json();
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* body was not JSON */
    }
    throw new ApiError(r.status, detail);
  }
  return r.status === 204 ? (undefined as T) : ((await r.json()) as T);
}

export const api = {
  createAoi: (geometry: Geometry, name?: string) =>
    call<AOI>("/aoi", { method: "POST", body: JSON.stringify({ geometry, name }) }),
  deleteAoi: (id: number) => call<void>(`/aoi/${id}`, { method: "DELETE" }),
  acquire: (aoi_id: number) => call<Job>("/data/acquire", { method: "POST", body: JSON.stringify({ aoi_id }) }),
  job: (id: string) => call<Job>(`/data/status/${id}`),
  stats: (aoiId: number) => call<BuildingStats>(`/aoi/${aoiId}/buildings/stats`),
  summary: (aoiId: number) => call<{ cards: Metric[] }>(`/dashboard/summary/${aoiId}`),
  building: (id: string) => call<BuildingDetail>(`/buildings/${encodeURIComponent(id)}`),
  geocode: (q: string) => call<GeocodeHit[]>(`/geocode?q=${encodeURIComponent(q)}`),
  regions: () => call<FeatureCollection>("/regions"),
  runResource: (aoi_id: number) => call<Job>("/solar/resource", { method: "POST", body: JSON.stringify({ aoi_id }) }),
  runExisting: (aoi_id: number) => call<Job>("/solar/existing", { method: "POST", body: JSON.stringify({ aoi_id }) }),
  runRoofs: (aoi_id: number, p: RoofParams) => call<Job>("/roofs/analyze", { method: "POST", body: JSON.stringify({ aoi_id, ...p }) }),
  resource: (id: number) => call<ResourceInfo>(`/solar/resource/${id}`),
  existing: (id: number) => call<ExistingResult>(`/solar/existing/${id}`),
  roofs: (id: number) => call<RoofResult>(`/roofs/${id}`),
  runOptimization: (aoi_id: number, p: OptParams) => call<Job>("/optimization/run", { method: "POST", body: JSON.stringify({ aoi_id, ...p }) }),
  optimization: (id: number) => call<OptSummary>(`/optimization/summary/${id}`),
  answersRegion: () => call<Answers>("/answers/region"),
  answersAoi: (id: number) => call<Answers>(`/answers/aoi/${id}`),
  detection: (id: number) => call<DetectionSummary>(`/detection/summary/${id}`),
  scene3d: (id: number) => call<Scene3D>(`/aoi/${id}/scene3d`),
  cycles: (id: number, tilt: number, az: number) => call<Cycles>(`/solar/cycles/${id}?tilt=${tilt}&azimuth=${az}`),
  forecast: (lat: number, lon: number, tilt: number, az: number) => call<Forecast>(`/weather/forecast?lat=${lat}&lon=${lon}&tilt=${tilt}&azimuth=${az}`),
  presets: () => call<{ appliances: Preset[]; note: string }>("/planner/presets"),
  recommend: (body: PlanRequest) => call<Recommendation>("/planner/recommend", { method: "POST", body: JSON.stringify(body) }),
  detections: (id: number) => call<FeatureCollection>(`/solar/detections/${id}`),
};

export async function pollJob(id: string, onUpdate: (j: Job) => void, intervalMs = 1500): Promise<Job> {
  for (;;) {
    const j = await api.job(id);
    onUpdate(j);
    if (j.status === "succeeded" || j.status === "failed") return j;
    await new Promise((res) => setTimeout(res, intervalMs));
  }
}
