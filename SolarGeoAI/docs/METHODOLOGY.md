# Methodology (as implemented)

This describes what the code does today. Planned work is listed separately at the end.

## 1. Areas of interest and geometry

AOIs are validated polygons (single GeoJSON Polygon, at most 500 vertices, 500 m² to 25 km², at least 90 % inside Islamabad Capital Territory from geoBoundaries). Self-intersections are rejected, never repaired. All areas, setbacks and spacing are computed in the WGS84 UTM zone of the geometry (EPSG:32643 for Islamabad) and stored as numbers; geometries are stored in EPSG:4326.

## 2. Building footprints

* **VIDA Open Buildings** (Google + Microsoft) is the primary source, read by bounding-box overlap from the national GeoParquet via HTTP range requests (DuckDB).
* **OpenStreetMap buildings** (Geofabrik Pakistan extract) fill gaps only. An OSM building is dropped if more than 50 % of its area is covered by the union of VIDA footprints. VIDA is never dropped in favour of OSM. Overlapping VIDA pairs (Google vs Microsoft) and OSM pairs drop the smaller footprint if more than 50 % of it lies inside the other. A residual limitation: an OSM building that is mostly uncovered but partly overlaps a VIDA footprint is kept whole.
* Identifiers are `<source>:<md5 of the 1e-7° snapped geometry>`, because VIDA's `boundary_id` is a region code shared by all buildings.
* Footprints are model-derived (VIDA) or volunteer-mapped (OSM). They are not a cadastral survey.

## 3. Solar resource and energy model

Resource: PVGIS-ERA5 hourly series 2005-2023 at the AOI centroid snapped to a 0.05° grid, with DEM horizon. Global horizontal = beam on horizontal + diffuse; DNI derived as (GHI - DHI) / cos(zenith) (zero when zenith exceeds 87°, capped at extraterrestrial). Cross-check: NASA POWER climatology.

Model (pvlib): solar position, Perez transposition (albedo 0.2), physical angle-of-incidence loss for beam, Marion diffuse IAM, SAPM cell temperature (open rack or close mount), PVWatts DC power with temperature coefficient (default -0.35 %/°C, an assumption that should be replaced by a datasheet value), a stated DC loss budget compounded as 1 - ∏(1 - lᵢ) (soiling 2, shading 3, mismatch 2, wiring 2, connections 0.5, LID 1.5, nameplate 1, availability 3 percent; PVWatts-style defaults, an assumption), then a PVWatts inverter (DC/AC 1.15, 96 % nominal). **Reported energy is AC. DC and AC are never mixed.** No separate performance ratio is applied on top. Performance ratio and capacity factor are reported as outputs.

Rapid mode: `E_annual = P_DC × Y_specific`, with Y_specific from a pvlib table over tilt (0-40°) and azimuth (90-270°) built per area and bilinearly interpolated, never extrapolated.

## 4. Existing PV (observed presence, estimated capacity)

Source: OSM features tagged `generator:source=solar` or `plant:source=solar` inside the region (extract of 2026-11-10 file date). Closed ways become polygons; solar thermal is dropped; nested and touching outlines are merged into one installation by union-find so that a plant outline containing generator outlines is counted once. Inside Islamabad Capital Territory this gave 6,651 merged installations, median outline 88 m², total 1.35 km².

Verification status is `verified` meaning *a person traced it in OSM*; the mapping date and the imagery they used are unknown, so presence today is not guaranteed. **Unmapped does not mean no PV**, so every existing total is a floor.

Capacity = outline area × kWp/m². Median 0.18 kWp/m² is EarthPV's constant for OSM outlines, an external calibration not validated for Islamabad here; the 5-95 % range 0.12-0.27 (lognormal) is an assumption. One shared conversion draw per Monte Carlo iteration. Generation uses a yield drawn from the simulated table's moderate-tilt, south-ish cells (tilt 0-30°, azimuth 135-225°, orientation of existing roofs being unknown) scaled by one of 19 observed ERA5 years.

## 5. Rooftop screening

Per footprint: setback inward by `setback_m` (default 0.8 m, mitre join), usable area = area after setback × (1 - obstacle fraction, default 25 %) - mapped existing PV area (A_usable = A_roof - A_existing - A_excluded). **Existing PV is known only where mapped; elsewhere it is stored as unknown (NULL), not zero**, and treated as zero only in the arithmetic. Suitability: suitable at or above 40 m² usable, marginal from 15 m², otherwise unsuitable (thresholds are assumptions).

Capacity density: flush mounting 0.85 × module kWp/m²; tilted rows use a ground coverage ratio that avoids row-to-row shading at solar noon on the winter solstice, `GCR = cos b / (cos b + sin b / tan α)`, α = 90° - |lat| - 23.44°, giving kWp per roof m² = module kWp/m² × GCR / cos b. Times a layout efficiency (default 0.85, an assumption standing in for real packing on small irregular roofs). Module default 550 Wp, 2.279 × 1.134 m.

This is a **screening estimate from footprints**. It cannot see roof slope, tanks, stair rooms, structure or shadows, and it is not an engineering design or an optimized layout. The geometric optimizer (Phase 3, not yet implemented) is the authoritative layout step.

## 6. Uncertainty (Monte Carlo, GPU when available)

2,000 draws (4,000 for existing PV), fixed seeds recorded in results, on CUDA with CPU fallback. Shared terms (one per draw, because the unknowns are systematic): area-mean obstacle fraction Triangular(f - 0.15, f, f + 0.15); layout efficiency Triangular(0.70, chosen, 0.95); one observed ERA5 year; model-structure factor Uniform(0.95, 1.02). Per roof: obstacle fraction = area mean + Normal(0, 0.08). Reported central value is the Monte Carlo median; intervals are the 5th to 95th percentile **under these stated assumptions**, not measured error. Treating roofs as independent would give an interval under 1 % wide, which would be false precision; a test guards this.

## 7. Reference result (F-11 area, 4.1 km², AOI 7, before OSM gap-fill)

| Quantity | Value |
| --- | --- |
| Buildings | 7,282 (VIDA) |
| Mapped PV installations | 912 (95,340 m² of outlines) |
| Existing capacity, mapped only (floor) | 17.1 MWp DC (11.3-26.2); 25.0 GWh AC/yr (16.4-38.6) |
| Roofs with mapped PV | 1,129 buildings |
| Roofs by suitability | 3,140 suitable, 1,443 marginal, 2,699 unsuitable |
| Usable roof area | 484,094 m² |
| Screening potential (default parameters, tilted rows 25° south) | 55.0 MWp DC (46.1-64.5); 85.5 GWh AC/yr (71.2-101.5) at 1,581 kWh/kWp |

Screening potential and existing capacity must not be added: potential is computed on roof area net of mapped PV only, and unmapped existing PV is unknown.

## 8. Not yet implemented

OR-Tools panel layout optimizer; Sentinel-2 acquisition and preprocessing; EarthPV and YOLO detection; roof classifier; capacity calibration; Sentinel-1; exports (GeoJSON, GeoPackage, CSV, PDF).
