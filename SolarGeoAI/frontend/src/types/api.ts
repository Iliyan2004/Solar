export type Geometry = { type: string; coordinates: unknown };
export interface FeatureCollection {
  type: "FeatureCollection";
  features: unknown[];
}

export interface AOI {
  id: number;
  name: string;
  kind: string;
  area_km2: number;
  utm_epsg: number;
  created_at: string;
  geometry: Geometry;
  buildings_acquired: boolean;
}

export type JobStatus = "queued" | "running" | "succeeded" | "failed";

export interface Job {
  id: string;
  study_area_id: number | null;
  kind: string;
  status: JobStatus;
  progress: number;
  message: string | null;
  result: Record<string, unknown> | null;
  error: string | null;
  attempts: number;
}

export interface Metric {
  label: string;
  value: number | null;
  unit: string | null;
  status: "computed" | "not_available";
  kind: "observed" | "derived_from_stored_data" | "estimate" | "none";
  message: string | null;
}

export interface BuildingStats {
  selected_area_km2: number;
  n_buildings: number;
  total_footprint_area_m2: number;
  mean_footprint_area_m2: number;
  median_footprint_area_m2: number;
  by_source: Record<string, number>;
  size_classes: Record<string, number>;
  buildings_per_km2: number;
  footprint_coverage_fraction: number;
}

export interface BuildingDetail {
  building_id: string;
  source: string;
  location: { lon: number; lat: number };
  footprint_area_m2: Metric;
  source_confidence: number | null;
  provenance: Record<string, unknown>;
  pv_detection_probability: Metric;
  existing_capacity_kwp: Metric;
  existing_generation_kwh_year: Metric;
  available_roof_area_m2: Metric;
  suitability: string | null;
  screening_capacity_kwp: Metric;
  screening_generation_kwh_year: Metric;
  proposed_panel_count: Metric;
  additional_capacity_kwp: Metric;
  additional_generation_kwh_year: Metric;
  assumptions: Record<string, unknown> | null;
}

export interface GeocodeHit {
  name: string;
  lon: number;
  lat: number;
  bbox: number[];
  attribution: string;
}

export interface YieldCell {
  tilt_deg: number;
  azimuth_deg: number;
  specific_yield_kwh_kwp: number;
}

export interface ResourceInfo {
  id: number;
  lat: number;
  lon: number;
  elevation_m: number;
  provider: string;
  dataset: string;
  period_start: string;
  period_end: string;
  license: string;
  source_url: string;
  monthly: { ghi_kwh_m2: Record<string, number> };
  annual: {
    ghi_kwh_m2_year: number;
    dni_kwh_m2_year: number;
    dhi_kwh_m2_year: number;
    ghi_interannual_cv_percent: number;
    temp_air_mean_c: number;
    wind_speed_mean_ms: number;
    specific_yield_table: YieldCell[];
    best_orientation: YieldCell;
    nasa_ghi_difference_percent: number | null;
    reference_system: {
      tilt_deg: number;
      azimuth_deg: number;
      specific_yield_kwh_kwp_ac: number;
      capacity_factor_dc: number;
      performance_ratio: number;
      poa_kwh_m2_year: number;
      monthly_kwh_ac: Record<string, number>;
      yield_p05_p95_across_years: [number, number];
      assumptions: Record<string, unknown>;
    };
  };
}

export type Q3 = [number, number, number];

export interface ExistingResult {
  n_mapped_installations: number;
  n_installations_in_region: number;
  mapped_outline_area_m2: number;
  median_installation_area_m2: number | null;
  capacity_kwp_dc_q05_q50_q95: Q3;
  annual_kwh_ac_q05_q50_q95: Q3;
  caveat: string;
  assumptions: Record<string, unknown>;
  interval: string;
  mc_device: string;
}

export interface RoofResult {
  n_buildings: number;
  n_buildings_with_mapped_pv: number;
  mapped_pv_area_on_roofs_m2: number;
  n_by_suitability: { suitable: number; marginal: number; unsuitable: number };
  total_footprint_area_m2: number;
  candidate_roof_footprint_area_m2: number;
  estimated_usable_area_m2: number;
  aggregate_capacity_kwp_q05_q50_q95: Q3;
  aggregate_energy_kwh_q05_q50_q95: Q3;
  specific_yield_kwh_kwp: number;
  orientation: { tilt_deg: number; azimuth_deg: number };
  mc_device: string;
  label: string;
  interval_definition: string;
  params: Record<string, unknown>;
}

export interface RoofParams {
  setback_m: number;
  obstacle_fraction: number;
  scenario: "tilted_south" | "flush";
  tilt_deg: number;
  azimuth_deg: number;
  layout_efficiency: number;
  module: { power_wp: number; length_m: number; width_m: number };
}

export type AnswerStatus = "observed" | "estimate" | "scenario" | "not_available" | "unquantified";

export interface PlacementRow {
  n: number;
  area_m2: number;
  capacity_mwp_median: number;
  share_of_area: number;
}

export interface ProvinceRow {
  province: string;
  n_installations: number;
  outline_area_km2: number;
  capacity_mwp_median: number;
  share_tagged_roof: number;
}

export interface PublishedComparison {
  name?: string;
  n_reference?: number;
  n_matched_in_osm?: number;
  n_not_in_osm?: number;
  not_in_osm_area_km2?: number;
  not_in_osm_capacity_mwp_median?: number;
  error?: string;
}

export interface Answers {
  scope: "region" | "aoi";
  aoi_id: number | null;
  conversion: { median_kwp_per_m2: number; p05: number; p95: number; basis: string };
  q1: {
    question: string;
    status: AnswerStatus;
    message?: string;
    n_installations?: number;
    outline_area_m2?: number;
    capacity_mwp_q05_q50_q95?: Q3;
    annual_generation_gwh_q05_q50_q95?: Q3;
    answer?: string;
    reliability?: string;
  };
  q2: {
    question: string;
    status: AnswerStatus;
    message?: string;
    n_installations?: number;
    n_cells_with_pv?: number;
    grid_cell_deg?: number;
    share_in_top10_cells?: number;
    top_cells?: { lon: number; lat: number; n: number; capacity_mwp_median: number }[];
    reliability?: string;
  };
  q3: { question: string; status: AnswerStatus; message?: string; placement?: Record<string, PlacementRow>; rule?: string; reliability?: string };
  q4: { question: string; status: AnswerStatus; message?: string; rows?: ProvinceRow[]; n_total?: number; reliability?: string };
  q5: {
    question: string;
    status: AnswerStatus;
    measured: {
      large_arrays_vs_published_inventories: Record<string, PublishedComparison> | string;
      ai_detection_of_unmapped_pv: { status: AnswerStatus; message: string };
    };
    what_if_recall: { assumed_osm_recall: number; implied_total_installations: number; implied_missing_installations: number; implied_total_capacity_mwp: number }[];
    reliability: string;
  };
  q6: {
    question: string;
    status: AnswerStatus;
    message?: string;
    outline_area_quantiles_m2?: Record<string, number>;
    typical_capacity_kwp_median?: number;
    size_classes?: { class: string; n: number; area_m2: number }[];
    axis_bearing_hist?: { bin_edges_deg: number[]; counts: number[] };
    orientation_note?: string;
    proposed_layout_orientation?: Record<string, number> | null;
    reliability?: string;
  };
  q7: { question: string; status: AnswerStatus; summary: string; items: { source: string; status: string; effect: string; how_handled: string }[] };
}

export interface OptParams {
  objective: "max_capacity" | "max_energy";
  orientation_mode: "tilted_south" | "east_west" | "flush" | "mixed";
  tilt_deg: number;
  azimuth_deg: number;
  setback_m: number;
  obstacle_fraction: number;
  module: { power_wp: number; length_m: number; width_m: number };
}

export interface OptResult {
  scenario_id: string;
  objective: "max_capacity" | "max_energy";
  orientation_mode: string;
  n_roofs_analysed: number;
  n_roofs_with_mapped_pv: number;
  n_roofs_with_panels: number;
  solver_status_counts: Record<string, number>;
  n_panels: number;
  capacity_kwp_dc: number;
  energy_kwh_ac: number;
  energy_kwh_ac_q05_q50_q95: Q3;
  specific_yield_kwh_kwp: number | null;
  panel_area_m2: number;
  panels_by_orientation: Record<string, number>;
  existing: { capacity_kwp_q: Q3; energy_kwh_q: Q3; is_floor: boolean } | null;
  limits: string;
  total_solve_seconds: number;
}

export interface OptSummary {
  latest: OptResult;
  max_capacity: OptResult | null;
  max_energy: OptResult | null;
}

// ---------------------------------------------------------------- sun, weather, planner, 3D scene
export interface SceneFeature { type: "Feature"; geometry: { type: string; coordinates: unknown }; properties: Record<string, unknown> }
export interface SceneFC { type: "FeatureCollection"; features: SceneFeature[] }
export interface Scene3D {
  buildings: SceneFC;
  panels: SceneFC;
  existing_pv: SceneFC;
  n_panels_total: number;
  panels_truncated: boolean;
  height_note: string;
  height_sources: Record<string, number>;
}

export interface Cycles {
  scope: string; dataset: string; period: [number, number]; lat: number; lon: number; local_time: string; label: string;
  system: { tilt_deg: number; azimuth_deg: number; capacity_kwp_dc: number; output: string };
  heatmap: { months: number[]; hours: number[]; ghi_w_m2: number[][]; ac_kw_per_kwp: number[][] };
  monthly: { temp_air_c: number[]; ghi_kwh_m2: number[]; ac_kwh_per_kwp: number[] };
  typical_days: Record<string, Record<string, { date: string; kt_day: number; ghi_w_m2: number[]; ac_kw_per_kwp: number[]; kwh_per_kwp: number }>>;
  cloud: {
    definition: string; clear_sky_model: string; mean_kt: number;
    annual_share_of_daylight_hours: Record<string, number>; annual_share_of_pv_energy: Record<string, number>;
    monthly_share: Record<string, number[]>;
  };
}

export interface Forecast {
  status: string; source: string; retrieved_at: string; lat: number; lon: number; elevation_m: number; model_note: string;
  system: { tilt_deg: number; azimuth_deg: number };
  time_utc: string[]; time_local: string[]; now_index: number;
  hourly: Record<string, (number | null)[]> & { pv_ac_kw_per_kwp: number[]; sun_elevation_deg: number[]; sun_azimuth_deg: number[] };
  daily: { date: string; pv_kwh_per_kwp: number; ghi_kwh_m2: number; cloud_cover_mean_pct: number; uv_index_max: number; temp_max_c: number; precip_mm: number }[];
}

export interface Appliance {
  name: string; watts: number; quantity: number; hours_per_day: number; start_hour: number; duty_cycle: number; season: "all" | "summer" | "winter";
}
export interface Preset { name: string; watts: number; hours_per_day: number; start_hour: number; duty_cycle: number; season: "all" | "summer" | "winter"; source: string }

export interface SizingRow {
  target_solar_fraction: number; reachable: boolean; capacity_kwp: number | null; message?: string; diminishing_returns?: boolean;
  solar_fraction?: number; solar_fraction_p05_p95?: [number, number]; self_consumption_of_pv?: number | null;
  pv_generation_kwh_year?: number; grid_import_kwh_year?: number; grid_export_kwh_year?: number;
}
export interface PlanSummary {
  capacity_kwp: number; solar_fraction: number; solar_fraction_p05_p95: [number, number]; self_consumption_of_pv: number | null;
  pv_generation_kwh_year: number; grid_import_kwh_year: number; grid_export_kwh_year: number; basis?: string;
}
export interface Plan {
  status: string; label: string; specific_yield_kwh_kwp: number; ceiling_solar_fraction_no_battery: number;
  orientation: { tilt_deg: number; azimuth_deg: number };
  load: { annual_kwh: number; daily_kwh_mean: number; peak_kw: number; monthly_kwh: number[]; profile_kw_by_month_hour: number[][]; n_consumers: number };
  mean_diurnal_pv_kw_per_kwp: number[];
  sizing_for_solar_fraction: SizingRow[]; balanced: PlanSummary; net_zero: PlanSummary;
  curve: { capacity_kwp: number; solar_fraction: number; self_consumption_of_pv: number | null; grid_export_kwh_year: number }[];
  battery?: { capacity_kwh: number; at_capacity_kwp: number; without_battery: PlanSummary; with_battery: PlanSummary; gain_in_solar_fraction: number; note: string };
  assumptions: string[];
}
export interface WhereRoof {
  building_id: string; lon: number; lat: number; roof_area_m2: number; available_kwp: number; assigned_kwp: number; n_panels_available: number | null; annual_kwh_if_assigned: number;
}
export interface Where {
  status: string; message?: string; basis?: string; required_kwp?: number; area_available_kwp?: number; n_roofs_with_capacity?: number; strategy?: string;
  assigned_kwp?: number; requirement_met?: boolean; unmet_kwp?: number; n_roofs_used?: number; roofs?: WhereRoof[]; note?: string;
  single_roofs_that_fit?: (WhereRoof & { headroom_kwp: number; kwp: number })[]; n_single_roofs_that_fit?: number;
}
export interface Recommendation { plan: Plan; sizing_basis: string; sizing_basis_text: string; required_kwp: number; where: Where }
export interface PlanRequest {
  aoi_id: number; appliances: Appliance[]; n_consumers: number; tilt_deg: number; azimuth_deg: number; target_solar_fraction: number;
  battery_kwh: number; strategy: "fewest_roofs" | "smallest_first" | "best_fit_single"; sizing_basis: "target_fraction" | "balanced" | "net_zero";
}

export interface DetectionSummary {
  counts: { n_flagged: number; n_flagged_unmapped: number; n_scored: number };
  status: string; caveat: string;
  validation: {
    n_buildings: number; n_with_pixels: number; n_positive_osm_mapped: number; positive_rate: number; cv: string; roc_auc: number; pr_auc: number;
    baseline_area_only_roc_auc: number; baseline_area_only_pr_auc: number; pr_auc_if_random: number; threshold_flag_same_rate_as_osm: number;
    by_size: { class: string; n: number; n_pos: number; roc_auc: number | null; recall_at_threshold?: number; flag_rate_among_unlabelled?: number }[];
    top_features: [string, number][]; imagery: { n_scenes: number; date_range: string; source: string };
  };
}
