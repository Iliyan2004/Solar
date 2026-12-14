# SolarGeoAI Technical Reference

Living document. Rebuilt to PDF after every implementation step (`scripts/build_reference_pdf.py`). Every statement here is either verified in this repository, taken from a cited source, or explicitly marked as planned. Last updated: 2026-11-11 (end of Phase 2).

## 1. Purpose and scope

SolarGeoAI is a WebGIS platform for Islamabad, Pakistan (first region) that detects existing solar PV, estimates existing capacity and generation, finds usable rooftop area, and computes an optimized panel layout with additional capacity and generation. Architecture allows later expansion to Rawalpindi, Punjab, Pakistan and abroad.

Hard rules: no fabricated data; every number is labelled observed, estimated or not available; missing data is reported, never silently replaced.

Compute priority (user instruction): GPU first, then RAM, then CPU. CPU fallbacks are kept.

## 2. Development status

| Phase | Scope | Status |
| --- | --- | --- |
| 0 | Environment audit, research, data-source checks | Done (literature numeric verification still open, see section 6) |
| 1 | Geospatial foundation: database, API, map, AOI, real buildings | **Done and verified** |
| 2 | Solar resource, existing mapped PV, rooftop screening | **Done and verified** (45 backend tests, browser workflow test) |
| 3 | Panel placement optimizer | **Done and verified** (OR-Tools CP-SAT, geometry re-checked in PostGIS) |
| 3b | Key-question views, 3D sun/shadow view, weather, cycles, energy planner | **Done and verified** (63 backend tests, 2 browser tests) |
| 4 | Sentinel-2 and AI detection | **Partly done**: Sentinel-2 composite and per-building classifier validated; EarthPV large-array segmentation **blocked** (checkpoint download not permitted in this session) |
| 5 | Validation and calibration | Not started |
| 6 | Advanced pvlib energy modelling | Not started |
| 7 | Full WebGIS integration and exports | Not started |

## 3. Environment (measured 2026-11-11)

| Item | Value |
| --- | --- |
| OS | Windows 11 Home 10.0.26300 |
| CPU / RAM | Ryzen 7 7445HS, 12 threads / 31.2 GB |
| GPU | RTX 4050 Laptop, 6 GB VRAM (shared with other processes at audit time) |
| Python / Node | 3.12.10 / 24.19.0 |
| Docker, PostgreSQL, GDAL | not installed system-wide |

Decisions: conda environment in `C:\sgai\env` (micromamba, conda-forge) for GDAL and the geo stack; PostgreSQL + PostGIS from official Windows binary zips; OR-Tools via pip (no win-64 conda build); heavy data under `C:\sgai\data` to keep it out of OneDrive.

## 4. Data sources (verified reachable 2026-11-11)

| Source | Use | Access notes |
| --- | --- | --- |
| VIDA Open Buildings (Google + Microsoft) | Primary building footprints | Single 9.3 GB GeoParquet for Pakistan on source.coop; HTTP range reads with a bbox filter; requests need a User-Agent header |
| Overture Maps | Secondary buildings | S3 reachable; release directories are pruned, so pin and verify the release |
| OpenStreetMap | Third building source, PV labels | Main Overpass host timed out; `maps.mail.ru` mirror answered |
| Planetary Computer / CDSE / Earth Search STAC | Sentinel-2 L2A | All three answered |
| PVGIS v5.3 | Hourly irradiance and PV yield | API answered; ERA5 and SARAH data |
| NASA POWER | Supplementary climate | API answered |
| Global Solar Atlas | PVOUT reference | API returned 403: no public unrestricted API; use only what its license allows |
| Nominatim | Location search | Answered; usage policy requires a User-Agent and low request rate |
| Esri World Imagery tiles | Visual basemap only | Reachable; not used for bulk training (license) |

### 4.1 VIDA Open Buildings: verified schema and first query (2026-11-11)

File: `https://data.source.coop/vida/google-microsoft-open-buildings/geoparquet/by_country/country_iso=PAK/PAK.parquet` (9.3 GB). Columns: `boundary_id`, `bf_source` (google or microsoft), `confidence`, `area_in_meters`, `s2_id`, `country_iso`, `geohash`, `geometry` (WGS84), `bbox` struct (xmin, ymin, xmax, ymax).

DuckDB with `httpfs` reads it by HTTP range requests; a bbox-struct filter on lon 72.80-73.40, lat 33.40-33.90 (Islamabad plus Rawalpindi surroundings, wider than the city) returned in about 46 s: 1,691,021 Google footprints (sum 182.97 km2, mean confidence 0.784) and 41,862 Microsoft footprints (sum 2.68 km2, confidence null). The query ran from this machine over plain HTTPS; the schema describe call took about 23 s. These counts are for the bbox, not the city boundary, and are not yet deduplicated across the two sources.

## 5. EarthPV (primary detection reference)

Source: github.com/open-energy-transition/earthpv, code MIT, released model weights Apache-2.0, data outputs ODbL. Its README labels it alpha research software relying heavily on LLM-generated content, so its numbers are treated as claims to test, not facts.

Verified from its code and docs:

* Model: TerraMind 1.0 tiny fine-tuned with TerraTorch, UNet decoder (256-128-64-32) on ViT blocks 2, 5, 8, 11; 8.2 M parameters; 33 MB checkpoint `earthpv_segmentation_v14.ckpt` (release `segmentation-model-v14-2026-10-23`, SHA-256 `d39d38a864d249c9eff8e6eaf5e5b8d8388ce2c2c9c1f0f1ab66d3bf1a89bbbe`).
* Input: 10 Sentinel-2 L2A bands in order B02, B03, B04, B05, B06, B07, B08, B8A, B11, B12 as raw digital numbers divided by 10,000; the +1000 processing-baseline offset is kept, not subtracted. Median composites over a clear season.
* Inference: 224 x 224 px windows, stride 104 px (not a multiple of the 16 px patch), 2-D Hann taper overlap-add, softmax class 1 = PV, production threshold 0.3.
* Intended size: arrays of about 400 m2 and larger plus ground-mount; smaller rooftop systems need a separate per-building classifier (its `roofclf`) calibrated locally.
* Its published recall on 41 hand-mapped Pakistani areas, by panel area: above 100 m2 91-99%; 50-100 m2 82%; 20-50 m2 47%; below 20 m2 20-29%; about 1 in 10 PV-free buildings flagged. These are EarthPV's own figures; SolarGeoAI reports only its own evaluation runs.

## 6. Literature (verification status)

| Reference | Verified so far | Still to verify from the original |
| --- | --- | --- |
| Lodhi et al. 2024, Energy 304, doi:10.1016/j.energy.2024.132256 | Citation, authors, Islamabad case study of existing rooftop PV and future potential | Method details, metrics, numeric results |
| Yu et al. 2018, DeepSolar, Joule, doi:10.1016/j.joule.2018.11.021 | Citation; trained on about 370,000 tiles; nationwide US database | Exact precision and recall from the paper |
| Kruitwagen et al. 2021, Nature 598:604-610, doi:10.1038/s41586-021-03957-7 | Citation; installations above 10 kW; 68,661 facilities; status end of 2018; Zenodo 5005868 | Imagery sources and headline precision/recall from the paper itself |
| Smart Cities 2024, doi:10.3390/smartcities7060153 | Not yet read | All |
| Sci. Data 2025, doi:10.1038/s41597-025-04985-y | Not yet read | All |

## 7. Architecture (Phase 1 implemented)

Independent modules: `geospatial/` (acquisition, buildings, utilities), `backend/app/` (API, services, core), `frontend/` (React, TypeScript, MapLibre GL JS, Terra Draw), `database/migrations/` (plain SQL, applied at API start and recorded in `schema_migrations`). Later phases add `solar_energy/`, `optimization/`, `ai_models/`.

### 7.1 Runtime layout

| Component | Where | Port |
| --- | --- | --- |
| PostgreSQL 16.9 + PostGIS 3.6.1 (official Windows binaries, no installer run) | `C:\sgai\pg`, data in `C:\sgai\pgdata` | 5434 |
| Python 3.12 conda env (GDAL, geopandas, rasterio, pvlib, DuckDB, FastAPI, torch 2.11+cu128, terratorch 1.2.14, ortools 9.15) | `C:\sgai\env` | none |
| FastAPI (`uvicorn backend.app.main:app`) | project root | 8011 |
| Vite dev server, proxies `/api` to 8011 | `frontend/` (`node_modules` is a junction to `C:\sgai\fe\node_modules`) | 5173 |

### 7.2 Database (migration 001)

All 15 specified tables exist: study_areas, buildings, satellite_imagery, solar_training_labels, solar_detections, rooftop_predictions, solar_resources, existing_capacity, generation_estimates, roof_constraints, candidate_panels, optimized_layouts, analysis_jobs, model_versions, validation_results; plus `acquisition_tiles` (which 0.02 degree tiles of a building source are stored) and `schema_migrations`. Geometries are SRID 4326 with GiST indexes and foreign keys; metric values are computed in UTM and stored as numbers. `roof_constraints.existing_pv_area_m2` is nullable so that unknown existing PV is never stored as zero.

### 7.3 API (Phase 1)

| Method and path | Purpose |
| --- | --- |
| GET /api/health | API and PostGIS status |
| GET /api/regions | Supported region polygons (Islamabad Capital Territory) |
| GET /api/geocode?q= | Nominatim place search (1 req/s, cached) |
| POST /api/aoi, GET/DELETE /api/aoi/{id} | Create (validated), read, delete an area of interest |
| POST /api/data/acquire, GET /api/data/status/{job_id} | Background building retrieval job and its progress |
| GET /api/aoi/{id}/buildings/stats | Counts and areas computed from stored geometries (409 if not retrieved yet) |
| GET /api/tiles/aoi/{id}/{z}/{x}/{y}.pbf | PostGIS ST_AsMVT vector tiles of the AOI's buildings |
| GET /api/buildings/{building_id} | Building detail; unrun analyses are `not_available` |
| GET /api/dashboard/summary/{id} | KPI cards; unrun analyses are `not_available` with the message "Analysis not available — processing required." |

AOI validation rejects non-polygons, bow-ties, out-of-range coordinates, more than 500 vertices, areas under 500 m2 or over 25 km2, and areas with less than 90% inside the supported region.

### 7.4 Building acquisition and cleaning

The AOI is mapped to 0.02 degree tiles; only tiles not already in `acquisition_tiles` are fetched, by a single DuckDB bbox query on the union of the missing tiles (bbox overlap, so edge buildings are included). Cleaning: invalid geometries repaired with `make_valid` and counted, multipart results split, exact duplicates removed, areas computed in the UTM zone of the batch, overlap resolution across sources (smaller footprint dropped if over 50% of it lies in another). Results are inserted with `ON CONFLICT DO NOTHING`. Limitation: overlap resolution runs inside each fetched batch, so two overlapping footprints fetched in different batches (different tiles) are not compared.

Measured: a 4.1 km2 area around F-11 fetched 29,356 footprints (the tile union is larger than the AOI) in 37.8 s cold, and 0.05 s once cached; 7,282 buildings intersect the AOI (6,980 Google, 302 Microsoft), mean footprint 136 m2, median 68 m2, footprints cover 24% of the area.

## 8. Methods implemented so far (Phase 2)

The full description is in `METHODOLOGY.md`; validation evidence is in `VALIDATION.md`. Summary:

* **Resource.** PVGIS-ERA5 hourly 2005-2023 at the AOI (GHI 1,833 kWh/m2/yr at F-11, NASA POWER agrees within -2.3 %).
* **Energy model.** pvlib chain with a stated, compounded loss budget and an inverter stage; output is AC. Against PVGIS's own PV power on identical inputs it is +3.5 % to +4.9 % high with hourly correlation above 0.999; the bias is thermal (temperature coefficient, mounting), recorded as model-structure uncertainty and not tuned away.
* **Existing PV.** OpenStreetMap hand-mapped installations (6,651 merged inside Islamabad), stored as observed presence. Capacity is outline area times 0.18 kWp/m2 (EarthPV constant, not validated here). The total is a floor because unmapped is not absent.
* **Rooftop screening.** Setback, obstacle allowance, mapped-PV subtraction, suitability classes, row-spacing-aware capacity density, layout efficiency; unknown existing PV is NULL, never zero.
* **Uncertainty.** GPU Monte Carlo with shared systematic terms; intervals are 5th-95th percentiles under stated assumptions.
* **Buildings.** VIDA primary, OSM gap-fill (VIDA never dropped for OSM).

F-11 reference result (4.1 km2, 7,282 buildings): mapped existing 17.1 MWp DC (11.3-26.2), 25.0 GWh/yr; screening potential 55.0 MWp DC (46.1-64.5), 85.5 GWh/yr (71.2-101.5). Existing and potential must not be added.

Equations still to be implemented, as specified:

* Existing large arrays: P_DC = A_PV x eta x G_STC.
* Rooftop systems from detection: E(P_i) = p_i x E(P_i | PV), aggregated over buildings.
* Optimizer: maximize sum(P_i x_i) or sum(E_i x_i) with x_i in {0,1}, panels inside usable area, non-overlapping, setbacks and spacing respected.
* Totals: P_total = P_existing + P_additional; E_total = E_existing + E_additional; no percentage increase when existing generation is zero.

## 8b. Methods added in Phase 3 and the 3D/planner work

* **Optimizer.** Per roof: candidate rectangles for each orientation option (tilted rows, east-west 10 deg, flat), plan footprint w x L cos(tilt), shadow strip L sin(tilt)/tan(alpha) with alpha = 90 - |lat| - 23.44 (winter-noon sun), conflict graph, CP-SAT maximising capacity or energy, greedy hint and fallback, coverage cap as a statistical obstacle allowance, mapped PV and setbacks excluded. Optimal only over the generated candidates. Solved in spawned worker processes (OR-Tools and PyArrow cannot share a Windows process); a broken pool is retried with fewer workers instead of reporting false solver failures. Tests re-check in PostGIS that every panel lies inside its roof, respects the setback, overlaps no other panel and avoids mapped PV.
* **Bug fixed during verification.** Roofs straddling the area edge ignored mapped PV lying outside the area polygon, so panels were placed on existing PV. Mapped PV is now selected by intersection with the roofs (`roof_detections`).
* **Key questions.** `/api/answers/*` and a drawer answer the seven questions from stored data with an observed / estimate / scenario / not-available status each, a what-if OSM-recall slider and an uncertainty ledger.
* **Daily and seasonal cycles.** `/api/solar/cycles`: month x hour GHI and modelled PV from the stored 19-year series, typical overcast / median / clear days (real days of the series), cloud classes from the clear-sky index kt = GHI / Ineichen clear-sky GHI (clear >= 0.70, overcast < 0.40; thresholds stated, not a standard). Local time UTC+5.
* **Weather.** `/api/weather/forecast`: Open-Meteo (CC BY 4.0, non-commercial) cloud layers, UV, temperature, wind, rain, GHI/DNI/DHI; the forecast radiation runs through the same pvlib chain to give modelled PV per kWp. Only coordinates rounded to 0.05 deg are sent. If the service fails an error is shown, never substitute data.
* **3D view.** deck.gl panels (each lifted by depth x tan(tilt) along its azimuth), MapLibre extruded buildings, sun position from suncalc, ground shadows (convex hull of footprint and its sun-offset copy, exact for convex footprints), light colour, sky and basemap brightness driven by sun elevation and cloud cover, sun-path polar plot, play-day and solstice controls. Building heights: OSM height, OSM levels x 3.2 m, otherwise an assumed 6 m, labelled as such; heights affect only this view.
* **Energy planner.** Appliances (W, kW, BTU/h, hp), quantity, hours, start hour, duty cycle, season. Hourly simulation over 2005-2023 against the load: solar share (5-95% across years), PV self-consumption, import, export, optional battery (90% usable, 90% round trip, C/2, generic assumptions). Sizing: balanced (PV >= 70% used on site), target share (reports unreachable when the daylight ceiling is lower), annual balance. Roofs are ranked from the optimizer result if present, otherwise screening potential, and highlighted in 3D.

## 8c. Detection of unmapped PV (Phase 4, partial)

* **Imagery.** Sentinel-2 L2A (free, public AWS STAC), 8 least-cloudy scenes per tile, Oct-Dec 2025, SCL classes 4-7 kept, per-pixel median at 10 m on UTM 43N, 10 EarthPV bands as raw DN, 20 m bands bilinear. Built for the analysed part of Islamabad (about 21 x 12 km).
* **Classifier.** Per building: band means and spread inside the footprint, NDVI/NDBI/brightness, 50 m context, roof area. XGBoost on the GPU. Labels are positive-unlabelled: a building with OSM-mapped PV is positive, everything else is unlabelled, not negative.
* **Validation (23,912 buildings, 2,132 positives, 1 km spatial blocks, 5 folds).** ROC-AUC 0.88 versus 0.80 for roof size alone; PR-AUC 0.44 versus 0.10 for random. At a threshold flagging as many buildings as OSM maps, recall of OSM-mapped PV is 3% (<50 m2), 19% (50-200 m2), 58% (200-1000 m2); 0.07%, 2.2% and 20% of unlabelled buildings are flagged in those classes. Skill is real but modest and concentrated in mid-size roofs; small roofs are at the limit of 10 m pixels.
* **Interpretation.** Flags are candidates to inspect. They are not counted into installed capacity. PU labels mean precision cannot be measured, and a flagged unlabelled building may be unmapped PV or a false alarm.
* **Not done.** EarthPV TerraMind segmentation for large arrays: the released checkpoint is a pickled file and the download was refused by this session's permission check; it needs the user's go-ahead or a manually placed file at `C:\sgai\data\models`. YOLO was not run because no licensed high-resolution imagery exists for Islamabad (OpenAerialMap has none).

## 9. Known limitations and blocked items

* TerraTorch and OR-Tools conflict on Windows when TerraTorch's native libraries load first (`WinDLL ... procedure could not be found`). Importing `ortools` before `torch`/`terratorch` works; the optimizer is kept in its own module so the API never needs both in one import chain.
* Putting PostgreSQL's `bin` directory on PATH before running the conda Python breaks its DLL loading; `scripts/start_dev.ps1` only uses PostgreSQL by full path.
* npm replaces a junctioned `node_modules` with a real directory; after `npm install` move it back to `C:\sgai\fe\node_modules` (the junction target must itself be named `node_modules` for Node to resolve sibling packages).
* The Esri satellite basemap is a visual reference only and is never read for analysis.

* No GPU-accelerated path exists for OR-Tools CP-SAT or Shapely geometry; these run on CPU.
* Global Solar Atlas has no unrestricted public API.
* Sentinel-2 cannot resolve individual small rooftop modules; claims are limited accordingly.

* Windows: the conda MKL 2026.1 build crashed NumPy matrix multiplication (fatal `0xc06d007f`); BLAS was switched to OpenBLAS (`libblas=*=*openblas`), after which NumPy, SciPy, scikit-learn and CUDA PyTorch all work.
* An old API or Vite process can keep a port while a new one silently fails to bind; after a restart, check that served routes (`/openapi.json`) and the env (Mapbox tiles) are current.
* Clicking inside the selected AOI polygon makes Terra Draw emit an update with unchanged geometry; the app compares rounded coordinates so this is not treated as an edit.

## 10. Testing

| Layer | Command | Covers |
| --- | --- | --- |
| Unit | `pytest -m "not network"` | UTM zones, metric area vs spherical estimate, AOI validation errors, vertex limit, building cleaning (area, stable IDs, overlap, repair, duplicates) |
| Integration | `pytest` | Real PostGIS and real VIDA data: AOI errors (422), outside-region rejection, 404s, 409 before retrieval, "not available" KPIs, job completion, API statistics equal an independent SQL recomputation (count and UTM area within 1e-6), vector tile bytes, building detail, delete |
| Browser | `node frontend/e2e/phase1.e2e.cjs` | Real Edge: draws a polygon on the map, retrieves buildings, KPI count equals API count (220 in the recorded run), solar KPIs read "Not available", clicking a building opens the panel, no page errors |

Phase 2 added 13 unit tests (screening geometry with known answers, loss budget, yield interpolation, Monte Carlo invariants including a guard against falsely narrow intervals), 7 API integration tests on real data (invariants recomputed in SQL, monotonicity in setback, optimizer/AI cards stay not available) and 4 OSM gap-fill unit tests. The browser test `frontend/e2e/workflow.e2e.cjs` drives real Edge through: draw, retrieve buildings, run the full analysis, compare KPI cards with the API, mapped-PV overlay, colour modes, building click, and chart tabs.

Result at the end of Phase 2: 45 backend tests passed; frontend typecheck and production build clean; browser workflow test passed.

Phase 3 and the 3D work added: 11 optimizer unit tests, 4 Phase 3 API tests (geometric validity in SQL, KPI consistency, answers), 3 planner tests (energy conservation with and without battery), `frontend/e2e/workflow.e2e.cjs` (optimizer, panel layer) and `frontend/e2e/threed.e2e.cjs` (3D, shadows present by day and absent at night, forecast table, planner, 2D restore). Result: 63 backend tests passed; both browser tests passed.

## 11. Change log

* 2026-11-11: Environment audit, source reachability probes, EarthPV code and documentation read, reference PDF pipeline created.
* 2026-11-11: Phase 1 complete: PostGIS schema, FastAPI, tiled VIDA acquisition, React/MapLibre/Terra Draw UI, tests.
* 2026-11-11: Phase 2 complete: PVGIS+pvlib engine validated against PVGIS, OSM mapped PV as observed existing PV, rooftop screening with GPU Monte Carlo, OSM building gap-fill, Mapbox basemaps, redesigned dashboard with pipeline controls, charts and uncertainty.
* 2026-11-11: Phase 3 complete: OR-Tools optimizer, Key questions drawer, region inventory by province, mapped-PV overlap fix, solver pool retry.
* 2026-11-11: 3D sun/shadow view with deck.gl, Open-Meteo weather and UV, daily/seasonal cycle charts, appliance-based energy planner with roof recommendations.
* 2026-11-11: Exports (CSV, GeoJSON, GeoPackage). Phase 4 partial: Sentinel-2 composite, per-building PV-likeness classifier with spatial-block validation, map layer, AI detection tab, answers and KPI wired. EarthPV segmentation blocked on checkpoint download.
