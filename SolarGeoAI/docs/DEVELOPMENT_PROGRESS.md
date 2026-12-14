# Development progress

## Phase 1: working geospatial foundation

Status: complete and verified (2026-11-11).

Completed components: environment (conda + PostgreSQL/PostGIS without Docker), schema with all 15 specified tables, FastAPI service, tiled VIDA Open Buildings acquisition with cleaning and caching, vector-tile endpoint, React/TypeScript/MapLibre dashboard with search, polygon drawing/editing/deleting, layer controls, legend, KPI cards, building panel, size chart.

Files created: `database/migrations/001_init.sql`, `backend/app/{main,schemas}.py`, `backend/app/api/routes.py`, `backend/app/core/{config,db}.py`, `backend/app/services/buildings.py`, `geospatial/acquisition/{vida,regions}.py`, `geospatial/buildings/processing.py`, `geospatial/utilities/geo.py`, `frontend/src/**`, `frontend/e2e/phase1.e2e.cjs`, `scripts/*`, `docs/*`.

Datasets accessed: VIDA Open Buildings PAK (real query, 29,356 footprints cached around F-11), geoBoundaries PAK ADM1 (Islamabad polygon), OSM tiles, Nominatim (not exercised by tests), Esri tiles (basemap toggle only).

Tests executed / passed: 21 backend (unit + integration + real-data), frontend typecheck, production build, 1 browser E2E in Edge. All passed.

Acceptance criteria: draw an AOI in Islamabad (browser test), backend retrieves real buildings intersecting it, database stores them, frontend displays them, and count and area statistics equal an independent recomputation from the stored geometries (tested to 1e-6 relative).

Known issues: overlap resolution does not compare footprints across separately fetched batches; geocoding was not run in automated tests to respect Nominatim's usage policy; the browser test runs headless with software WebGL.

Blocked: none.

Next: Phase 2 (solar resource, rooftop screening, capacity scenarios, building-level results).

## Phase 2: solar resource, existing PV, rooftop screening

Status: complete and verified (2026-11-11).

Completed components: PVGIS-ERA5 resource provider with NASA POWER cross-check; pvlib simulation with loss budget and inverter; validation against PVGIS; specific-yield table and interpolator; OSM hand-mapped PV extraction, merging and storage; existing capacity and generation with GPU Monte Carlo; screening geometry (setback, obstacles, mapped-PV subtraction, GCR-based density); suitability classes; building-level results and vector-tile attributes; OSM building gap-fill; dashboard pipeline panel with editable parameters, mapped-PV overlay, suitability and potential colouring, grouped KPI cards with intervals, charts (monthly yield and irradiation, orientation grid, existing vs potential with whiskers, suitability) and a method tab; Mapbox streets and satellite basemaps from a gitignored token.

Files created: `solar_energy/**`, `optimization/roof_geometry/screening.py`, `geospatial/acquisition/{osm_pv,osm_buildings}.py`, `backend/app/services/{solar,existing,roofs}.py`, migrations 002-004, `backend/tests/test_phase2_*.py`, `frontend/src/{components,charts}/*`, `docs/{METHODOLOGY,VALIDATION,RESEARCH_REFERENCES}.md`.

Datasets accessed: PVGIS-ERA5 (real hourly series, 19 years), NASA POWER, Geofabrik Pakistan OSM extract (buildings and solar), Kruitwagen 2021 inventory (CC BY 4.0), TZ-SAM Q1 2024 (CC BY-NC, comparison only), Global Renewables Watch 2024 Q2: the last three downloaded but not yet clipped or displayed.

Tests executed / passed: 45 backend, frontend typecheck and build, browser workflow test. All passed.

Known issues: pvlib chain is 3.5-4.9 % above PVGIS (explained, in uncertainty); capacity-per-area constant for OSM outlines is not validated for Islamabad; partial overlaps between a kept OSM building and VIDA footprints are not clipped; Monte Carlo distributions are stated assumptions; no measured generation data exists to validate any energy figure.

Blocked: none. Pending requests from the user: YOLO evaluation for panel detection (Phase 4), use of the downloaded published inventories as labelled reference overlays.

Next: Phase 3 (OR-Tools optimizer).

## Phase 3: optimizer, key questions, 3D and planner

Status: complete and verified (2026-11-11).

Completed: OR-Tools panel optimizer (tilted, east-west, flat, mixed; capacity or energy objective); optimization job, panel vector tiles and KPI cards; Key questions drawer and region inventory; 3D view (deck.gl panels, extruded buildings, sun and shadows, sun path, cloud-aware light); Open-Meteo weather, UV and 7-day modelled PV; month-by-hour and cloud-class charts; appliance-based planner with battery option and roof recommendations.

Tests: 63 backend tests, workflow and 3D browser tests passed. Bug found and fixed by the geometry tests: mapped PV outside the area polygon was ignored for edge roofs.

Known issues: 3D heights are mostly assumed (6 m) because OSM rarely tags them; shadows are exact only for convex footprints and do not include trees or terrain; planner load is a repeated daily profile; battery parameters are generic.

Next: Phase 4 (AI detection of unmapped PV: AlphaEarth embeddings with OSM positive-unlabelled labels, Sentinel-2 EarthPV), then validation, exports and final documentation.

## Phase 4 (partial): Sentinel-2 building classifier, exports

Status: classifier complete and validated; EarthPV segmentation blocked.

Completed: Sentinel-2 median composite module and run; XGBoost per-building classifier with PU labels and spatial-block CV; scores stored in `rooftop_predictions`; flagged-building tiles, AI detection tab, KPI card and Key-question Q5 evidence; CSV/GeoJSON/GeoPackage exports.

Result: ROC-AUC 0.88 (roof-size-only baseline 0.80), PR-AUC 0.44 (random 0.10); recall of OSM-mapped PV 58% for 200-1000 m2 roofs, 3% below 50 m2.

Blocked: EarthPV checkpoint download (permission denied by the session's classifier; the file is a pickled checkpoint). Not attempted by other means.

Next: validation/calibration reports, performance pass, final documentation.

## Rebuild, UI redesign and thesis implementation (2026-12-01)

Environment rebuilt after `C:\sgai` was lost (micromamba env with CUDA PyTorch, PostgreSQL 17 + PostGIS 3.7, OSM extract, region inventory). Fixes found on the way: the PostGIS bundle overwrote PostgreSQL's libcurl; conda's MKL BLAS crashed numpy linear algebra (switched to OpenBLAS).

UI: glass interface (dark black/yellow, light amber), continuous colour ramps and gradient legends, continuous inventory surfaces, every overlay clipped to the drawn area, closeable panels with restore chips, info icons instead of inline text, Layers popover, 3D with coloured extrusions and native tilted panel strips (deck.gl overlay removed), screening before panel placement.

Thesis (S. Saghir proposal, Islamabad): see `docs/THESIS_IMPLEMENTATION.md`. Tests: 71 backend (incl. 8 thesis maths), workflow / answers / 3D browser tests.
