# Validation

Only evaluations that were actually run appear here. Anything not listed has not been validated.

## 1. Energy model vs PVGIS (run 2026-11-11)

**Question.** Does the pvlib chain (Perez transposition, physical angle-of-incidence loss, SAPM cell temperature, PVWatts DC) reproduce PVGIS's own PV power for the same location, period and orientation?

**Method.** `solar_energy/pvlib_models/validate_vs_pvgis.py`. Point 33.68°N 72.985°E (F-11, Islamabad), PVGIS-ERA5 hourly, 2005-2023 (166,536 hours). PVGIS PV power requested for a 1 kWp crystalline-silicon, free-standing system with 14 % total loss. Our chain was run on PVGIS's own irradiance components with the same 14 % loss and no separate inverter stage (PVGIS's loss includes the inverter), so the two outputs are comparable.

| Tilt / azimuth | PVGIS kWh/kWp/yr | Ours | Difference | Hourly correlation | Worst monthly difference |
| --- | ---: | ---: | ---: | ---: | ---: |
| 25° / 180° (south) | 1,594 | 1,668 | +4.59 % | 0.9996 | +6.4 % |
| 0° / 180° (flat) | 1,375 | 1,423 | +3.52 % | 0.9997 | +4.6 % |
| 15° / 90° (east) | 1,364 | 1,420 | +4.09 % | 0.9995 | +5.5 % |
| 30° / 270° (west) | 1,270 | 1,332 | +4.93 % | 0.9993 | +5.8 % |

**Reading.** Timing and shape agree almost perfectly (r above 0.999), and the offset is a nearly constant positive bias of 3.5 to 4.9 %. Sensitivity runs on the 25°/180° case show where it comes from:

| Variant | Difference vs PVGIS |
| --- | ---: |
| Default (gamma -0.35 %/°C, SAPM open rack, IAM) | +4.59 % |
| gamma -0.40 %/°C | +3.47 % |
| gamma -0.47 %/°C (PVWatts standard) | +1.90 % |
| Close-mount (roof) cell-temperature model | -0.82 % |
| No angle-of-incidence loss | +7.72 % |

The bias is explained mainly by thermal assumptions (temperature coefficient and mounting), which PVGIS fixes differently from ours; the angle-of-incidence loss moves the result by 3 percentage points, so it must stay on. **Conclusion:** our model is within about 5 % of PVGIS on identical inputs and slightly high with default assumptions. This is recorded as model-structure uncertainty: the Monte Carlo multiplies yields by a factor drawn uniformly from 0.95 to 1.02, covering both the high default and the low roof-mounted case. This was not tuned to match PVGIS.

**Not validated.** No measured generation data (meter or inverter output) was available, so neither PVGIS nor this model is validated against real Islamabad systems.

## 2. Solar resource cross-check

NASA POWER's climatological all-sky GHI was compared with the PVGIS-ERA5 mean at the same point on every resource run. For the 0.05° grid point near F-11 the recorded difference was -2.3 % (NASA lower). The two products are independent models. This is an agreement check, not a ground-truth validation.

## 3. Software invariants verified by automated tests

45 backend tests (all passing at the end of Phase 2), including: metric area in UTM against an independent spherical formula; setback arithmetic on a known 10 m by 10 m roof (64 m² after 1 m setback, 48 m² after 25 % obstacles); suitability thresholds; capacity proportional to usable area; compounded (not summed) loss budget; yield interpolation exact at table nodes and clipped, never extrapolated; Monte Carlo quantile ordering, seed reproducibility, zero contribution from ineligible roofs, and an aggregate interval that does not collapse for thousands of roofs; API statistics equal to an independent SQL recomputation (count and UTM area to 1e-6); usable area never exceeds the footprint; mapped-PV status consistent with stored areas; a tighter setback never reduces usable area; optimizer and AI cards remain "not available".

## 4. Not yet evaluated (blocked or pending)

* Building footprints: no independent accuracy assessment of VIDA or OSM footprints in Islamabad.
* Mapped PV: OSM completeness in Islamabad is unknown, so existing capacity is reported as a floor.
* AI detection (Phase 4), roof classification, capacity calibration and any precision/recall figure: not run, therefore no values are reported.
