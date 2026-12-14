# Thesis proposal implementation — Islamabad

Implementation of *A National Solar PV Inventory: GeoAI Detection, Installation Dating and Orientation from Sentinel-1/2* (S. Saghir, proposal defended 26 Nov 2026), scoped to Islamabad as agreed.

* Code: `thesis/`
* Outputs: `C:\sgai\data\thesis`
* API: `/api/inventory/*`
* Dashboard: **Inventory** drawer (8 tabs) and the PV-inventory map layers

**Study area.** Islamabad urban core, 72.965–73.18 °E, 33.645–33.75 °N (232 km²): 220,991 buildings ≥ 15 m² (VIDA Open Buildings + OSM gap-fill) and 6,217 hand-traced OSM PV outlines. Imagery runs Jan 2018 – Sep 2026.

## Results at a glance

| Question | Answer (Islamabad core) |
|---|---|
| Installed capacity, end 2025 | **234 MWp** (90 % CI 179–447), 1.6× the OSM-mapped floor of 143 MWp |
| Best detector | TESSERA embeddings: ROC-AUC 0.87 (0.84–0.89), PR-AUC 0.57. TerraMind 0.77, spectral S2 0.71 |
| Does Sentinel-1 help? | Marginally for spectral models (ΔPR-AUC +0.006 / +0.021); slightly worse for TerraMind and segmentation |
| Large arrays (≥ 400 m²) | U-Net (SSL4EO ResNet-50) finds 84 %, object precision 59 % |
| Installation year | Annual TESSERA dating: exact year 55 %, within 1 yr 80 % (56 of 64 imagery-dated arrays) |
| Installation quarter | Hybrid dating (TESSERA window + per-building change point): 68 % interval overlap |
| Effect of the Mar 2025 buyback cut | Robust downturn in the quarterly installation trend afterwards; immediate level change not robust; causality not established |
| Orientation from glint | Readable for ~7 % of arrays (12 % vs 5 % on non-PV controls); glint vs imagery azimuth: median 11°, 75 % within 20° |
| Clustering | Moran's I 0.59 (p = 0.001) |

## Objective 1 — reference data (`thesis/labels.py`, `thesis/wayback.py`)

* **Building labels.**
  * Positive: footprint ≥ 5 % covered by a traced outline (8,325 buildings).
  * Presumed negative: unlabelled buildings in 161 thoroughly mapped 500 m blocks (43,308).
  * Unlabelled: everything else (169,358).
* **Spatial splits.** 1 km blocks hashed 3:1:1 into train/val/test; every model uses them.
* **Dated reference: 64 arrays** in two independent size-stratified samples, interpreted on Esri World Imagery Wayback captures 2017–2025. Real capture dates come from the Wayback metadata layers. Confidence: 24 high, 23 medium, 17 low. 42 of 64 first appear in 2025.
* **Second interpreter.**
  * The dashboard **Reference** tab shows the 523 dated chips blind, without the first interpreter's answers.
  * Anyone can mark absent / present / unsure per capture.
  * Labels are stored per interpreter, and the app computes Cohen's κ per capture and first-present agreement (`/api/inventory/reference/agreement`).
  * The first interpretation is by Claude; the κ result appears as soon as a person completes the check.
* **OSM first-mapped dates.** All 566 outlines were first mapped in 2026 (one campaign), so they bound nothing. Reported, not used.
* **Orientation reference.** Panel-row facing read from 2026 imagery for the 16 largest glinting arrays (see Objective 4). Traced outline geometry follows Islamabad's 45°-rotated roofs, not module facing; it is reported as roof alignment only.

## Objective 2 — detection benchmark (`thesis/detect.py`, `thesis/seg.py`, `thesis/foundation.py`, `thesis/terramind_embed.py`)

Building level, test blocks only (5,658 labelled buildings, 803 PV), 90 % block-bootstrap intervals, McNemar tests for every pair:

| Model | ROC-AUC | PR-AUC | F1 |
|---|---|---|---|
| XGB-TESSERA (S1+S2 time series) | 0.869 (0.84–0.89) | **0.567** | 0.556 |
| LR-TESSERA | 0.872 (0.84–0.89) | 0.544 | 0.545 |
| XGB-TerraMind-S2 | 0.768 (0.71–0.80) | 0.342 | 0.413 |
| LR-TerraMind-S2 | 0.772 (0.73–0.80) | 0.334 | 0.405 |
| XGB-TerraMind-S2S1 | 0.750 (0.69–0.79) | 0.321 | 0.393 |
| XGB-S2S1 | 0.720 (0.68–0.75) | 0.274 | 0.365 |
| XGB-S2 | 0.703 (0.66–0.72) | 0.253 | 0.356 |
| LR-S2 (proposal's classifier) | 0.712 (0.67–0.74) | 0.242 | 0.370 |

* **TerraMind.** TerraMind-1.0-small runs in a separate environment (`C:\sgai\tm`, terratorch), so the main CUDA PyTorch is never replaced. Inputs are 2025 Q4 S2 L2A (10 of 12 bands, band-subset patch embedding) plus S1 RTC, standardised with the pretraining statistics. Tokens are 160 m; 64 PCA components per building.
* **Segmentation.** ResNet-50 U-Net with the SSL4EO-S12 MoCo encoder: pixel IoU 0.315, object recall ≥ 400 m² 84 %. With S1 added: IoU 0.303, recall 82 %.
* **Recall by roof size** (selected model): 16 % (< 50 m²), 62 % (50–200), 78 % (200–1000), 75 % (≥ 1000).

## Objective 3 — installation dating (`thesis/dating.py`)

* **Data.** 35 quarterly Sentinel-2 composites (2018 Q1 – 2026 Q3; SCL-masked medians; baseline-04.00 offset removed) and 35 Sentinel-1 RTC quarters.
* **Annual dating (TESSERA, 2018–2025).** One detector trained on 2025 labels, applied to every year's embedding. Exact year 55 %, within 1 yr 80 %, interval overlap 75 % (64-array reference).
* **Quarterly dating, as proposed (§5.7).** Classifier probability per quarter: **fails** (12 % overlap), because seasonal reflectance makes the detector fire early. A season-matched variant (each quarter scored by a model trained on the same season) removes the bias but has too little signal (validation AUC 0.65).
* **Quarterly dating, hybrid (adopted).**
  * The validated TESSERA year bounds the window.
  * Inside it, a per-building change point on season-normalised footprint spectra (log ratio to the same-quarter city median, standardised by the building's own noise) places the quarter.
  * Interval = change-point quarter ±1 quarter.
  * Result: 68 % overlap (68 % on high-confidence arrays). Without the padding: 56 % overlap at 3-month width.
* **Growth.** New capacity per quarter rises from ~5 MWp (2023 Q1) to ~10 MWp (2024 Q4 – 2025 Q1), then falls.
* **Completeness of 2025.** Late-2025 installations are under-detected (no 2026 TESSERA year). The share of each quarter first flagged in the following year is measured on 2021–2024 and used as a correction; results are reported both with and without it.

## Objective 4 — orientation from glint (`thesis/glint.py`)

* **Model.** Specular normal n = (s + v)/|s + v| from each scene's sun and per-band view angles. Joint likelihood over B03/B04/B08/B8A: shared tilt, azimuth and lobe width; band-specific illumination baseline (cos sun zenith, its square, view zenith) and amplitude A ≥ 0. Roof-edge and tilt prior. Neighbourhood pooling (empirical Bayes over confident arrays within 400 m).
* **Simulation on real geometry.** Specular normals span tilt 10–31° and azimuth 127–166° only, so 24 % of plausible orientations can glint at 10:30. Observable arrays: fit rate 87 %, median angular error 2.0°. Errors are reported as simulation-calibrated 90 % bounds (azimuth ±23°, tilt ±3°).
* **Real arrays.** 1,454 arrays ≥ 150 m², 359 scenes (2019–2025). Threshold set on 1,492 non-PV control roofs (5 % false glint). Result: 12.0 % of PV arrays glint, so ~7 % are readable. Median tilt 20°, azimuth 148°.
* **Longer record did not help.** Tripling the scenes (v1: 134 scenes, B08 only, 12.2 %) did not change the readable share. It is set by geometry: most Islamabad panels face due south, outside the glint window.
* **Validation against imagery.** For the 16 largest glinting arrays, facing read from panel rows on 2026 imagery: median azimuth difference 11°, 75 % within 20°, bias +13° (glint slightly more southward).
* **Sentinel-1.** Ascending-minus-descending asymmetry is in the detection features; it carries no usable orientation signal.

## Capacity and spatial analysis (`thesis/capacity.py`, `thesis/spatial.py`, `thesis/surfaces.py`)

* **Capacity.** P = Σ pᵢ·Aᵢ·cᵢ·ρ / r:
  * p: isotonic-calibrated probability
  * c: measured panel-covered share by roof size
  * ρ: 0.18 kWp/m² (90 % range 0.12–0.27)
  * r: 0.82, measured on held-out well-mapped blocks

  Result: 234 MWp (179–447) and 18,933 expected PV buildings.
* **Clustering.** Moran's I 0.59 (999 permutations).
* **Dashboard surfaces.** Continuous on a ~50 m lattice: kernel capacity density (integrates to 229 MWp), continuous Gi* with Gaussian weights, and grid stress. All are clipped to the user's drawn area.

## Supervisor additions (`thesis/additions.py`)

1. **Grid impact.** Demand is land-use specific (OSM land use: 128k residential, 5.8k institutional, 5.1k industrial, 4.9k commercial buildings; stated W/m² per class). Peak PV 195 MW against 488 MW daytime demand; 32 of 888 cells exceed local demand. No feeder data exists, so cells are ranked, not engineered.
2. **Dated reference.** 64 Wayback-interpreted arrays plus the blind second-interpreter tool.
3. **Policy natural experiment** (13 Mar 2025 buyback cut to Rs 10/unit).
   * Design: segmented regression on hybrid-dated quarterly installations, 2021 Q1 – 2025 Q4 (later quarters right-censored), with and without the 2025 completeness correction, against placebo dates.
   * Robust: the trend turned downward afterwards (−3.6 to −6.2 MWp per quarter per quarter, p < 0.05 in both specifications, larger than every placebo).
   * Not robust: the immediate level change (its sign depends on the correction).
   * Causality not established (panel prices are a confounder).
4. **Mountainous terrain.** Copernicus GLO-30 horizon: 126 of 920 cells lose > 5 % of direct beam to the Margalla Hills (max 51 %). Detector recall drops from 71 % (flat) to 58 % (rolling).
5. **Soiling and dust.** CAMS PM10 and ERA5 rain: mean loss 2.5 % (≈ 5 % in Dec–Jan). Cleaning every 14 days → 1.0 %.
6. **Scenarios.** Logistic adoption fitted to the validated annual curve (0.55/yr, midpoint ~2030) toward a technical potential of 2,921 MWp. Sliders in the dashboard.
7. **Thermal.** Landsat 8/9: PV and non-PV roofs differ by 0.01 °C at 100 m, so there is no usable signal. ECOSTRESS (70 m) needs a NASA Earthdata login; it can be added when an account is provided.

## Reproduce

```powershell
$env:PYTHONPATH = (Get-Location).Path; $env:GDAL_DATA = "C:\sgai\env\Library\share\gdal"
python -m thesis.study; python -m thesis.labels
python -m thesis.s2ts; python -m thesis.s1ts; python -m thesis.s2ts 2026Q1 2026Q2 2026Q3; python -m thesis.s1ts 2026Q1 2026Q2 2026Q3
python -m thesis.detect bench; python -m thesis.detect apply
C:\sgai\tm\python.exe thesis\terramind_embed.py C:\sgai\data\thesis\s2\s2_2025Q4.tif C:\sgai\data\thesis\s1\s1_2025Q4.tif C:\sgai\data\thesis\foundation small
python -m thesis.foundation; python -m thesis.seg; python -m thesis.capacity; python -m thesis.spatial
python -c "from thesis.dating import run, tessera_annual, quarterly_change_dating; run(); tessera_annual(); quarterly_change_dating()"
python -m thesis.glint simulate; python -m thesis.glint apply_v2
python -m thesis.additions soiling terrain grid_impact thermal policy scenario_params; python -m thesis.surfaces
```

Manual steps: Wayback interpretation (`python -m thesis.wayback`, `python -m thesis.wayback second` build the contact sheets; answers are in `dated_reference.json`) and the image-based orientation check (`glint/orientation_validation.json`).
