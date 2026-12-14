# Research references

Source of the list: `Solar_PV_Research_and_Websites.md` (compiled 2026-11-11, supplied with the project) plus the papers named in `MasterPrompt.md`. Verification column meaning:

* **Checked** = the fact was confirmed by this project against the original source or a primary record (Zenodo, GitHub, journal page, code).
* **Listed** = stated in the supplied list; not yet independently checked. Listed figures are never used as ground truth, only drawn beside our own results.

License and reuse notes matter because several datasets are non-commercial or share-alike.

## A. Pakistan

| # | Reference | Methods and data (as listed) | Reported figures (as listed) | Status | Relevance and use in SolarGeoAI |
| --- | --- | --- | --- | --- | --- |
| 1 | Lodhi et al. 2024, *Energy* 304, doi:10.1016/j.energy.2024.132256 | Open satellite data + deep learning; existing rooftop PV and 10-50% roof-use scenarios for Islamabad | ~19,000 arrays covering 0.8 km2; 75 km2 of suitable rooftops | Citation and authors checked; figures Listed | Closest baseline for Islamabad. Our screening mode uses roof-use scenarios too. Its totals are shown beside our results as a published reference, never scored against |
| 2 | Lodhi et al., ISPRS conference paper, Islamabad and Lahore | Mask R-CNN, DeepLab on Google Earth imagery | Over 85,000 arrays, about 140 GWh/yr (Islamabad), 370 GWh/yr (Lahore) | Listed (web search of the record agreed with the Islamabad/Lahore scope and an Islamabad untapped-potential figure of 5,502 GWh) | Shows how far published Islamabad array counts differ between studies (19,000 vs 85,000): a direct warning about uncertainty. Google imagery cannot be bulk-scraped; not used for training |
| 3 | Lodhi et al. 2025, *Int. J. Appl. Earth Obs. Geoinf.* 143, Karachi | Weighted ensemble of UNet, DeepLabv3, Mask2Former, SAM-LoRA, PSPNet; irradiance-based yield, CO2, LCOE | ~603 GWh/yr (Karachi) | Listed | Method reference for ensembles and yield; Karachi is the later expansion region |
| 4 | Preprint (Preprints.org, Jan 2026), Northern Khyber Pakhtunkhwa | ArcGIS Area Solar Radiation + building footprints; union-council ranking | n/a | Listed; not peer reviewed | GIS-only screening comparison; confirms the footprint + solar-radiation screening approach |
| 5 | Renewables First / HeraldX report, distributed solar mapping and grid impact | AI model trained on Pakistani rooftop imagery; feeder-level detection | n/a | Listed | Possible future use: feeder-level aggregation |
| 6 | Ember, Renewables First, TransitionZero, PRIED, 2026, "The solarisation of Pakistan's energy economy" | Customs imports 47 GW, TransitionZero sampling 27.5 GW, 5,300-household survey | National distributed solar estimates | Listed | National context and a sanity ceiling for city-scale totals; EarthPV also uses Ember import data as a ceiling |

## B. Global and method papers

| # | Reference | Status | Notes and decision |
| --- | --- | --- | --- |
| 7 | Kruitwagen et al. 2021, *Nature* 598, doi:10.1038/s41586-021-03957-7 | Checked: Zenodo record 5005868 is **CC BY 4.0**, v1.0.0, contains `predicted_set.geojson` (274.5 MB) and `global_pv_inventory_all.zip` (82.5 MB); Listed: 68,661 facilities, 423 GW at end 2018, installations above 10 kW | Downloaded. Used as a dated (2018) reference overlay of utility-scale PV near Islamabad. Not a rooftop inventory |
| 8 | Robinson et al., Global Renewables Watch, arXiv 2503.14860 | Checked: GitHub release v1.0 provides `solar_all_2024q2_v1.gpkg` and pretrained solar model `solar_model.ckpt` (v1.1); Listed: 86,410 solar polygons from PlanetScope | Polygons downloaded as a 2024 Q2 reference overlay. Its PlanetScope U-Net weights are a possible high-resolution comparison model; data license to confirm before any reuse |
| 9 | TransitionZero Solar Asset Mapper, Zenodo 11368204 | Checked: license **CC BY-NC 4.0** (non-commercial), version 1.0, Q1 2024, `2024Q1_final_analysis_polygons.gpkg` 33 MB | Downloaded for comparison only. Because of the non-commercial license it is never merged into training data or outputs that could be redistributed commercially |
| 10 | Dunnett et al. 2020, *Sci. Data* 7, doi:10.1038/s41597-020-0469-8 | Listed | OSM-derived; the OSM data itself is used directly |
| 11 | Yu et al. 2018, DeepSolar, *Joule*, doi:10.1016/j.joule.2018.11.021 | Checked: ~370,000 training tiles and a US database; Listed: Inception-v3, 1.47 M installations, about 1 billion tiles. Exact precision/recall not yet read from the paper | Two-stage idea (classify then segment) mirrors our two branches |
| 12 | Malof et al. 2016, *Applied Energy* 183 | Listed | Random Forest baseline concept; our building-level classifier uses RF/XGBoost/logistic baselines |
| 13 | HyperionSolarNet, arXiv 2201.02107 | Listed (0.96 accuracy, 0.82 IoU as listed) | Two-branch classify-then-segment design |
| 14 | Mujtaba and Wani 2021 | Listed | Model-comparison reference for segmentation networks on 0.3 m imagery |
| 15 | Mask2Former for PV segmentation (NSF PAR 10539735) | Listed | Transformer baseline option for high-resolution work |
| 16 | Review, *Renew. Sustain. Energy Rev.* 179, 2023 | Listed (link is to the journal volume) | Literature-review entry point |
| 17 | BDAPPV, Kasmi et al., *Sci. Data* 2023, doi:10.1038/s41597-023-01951-4 | Listed | French aerial imagery; useful for high-resolution method development, not for Islamabad Sentinel-2 training (domain differs, see EarthPV's finding that its roof classifier does not transfer to French residential PV) |
| 18 | Jiang et al., multi-resolution PV dataset, *ESSD* 2021 | Listed | Chinese 0.1-0.8 m samples; reserved for a possible high-resolution segmentation baseline |
| 19 | Stowell et al., UK PV dataset, *Sci. Data* 2020 | Listed | Crowdsourced OSM mapping model; same idea as the EarthPV loop |
| 20-23 | Zhang et al. 2022 (ESSD 14), Remote Sens. 14(24) 2022, Wang et al., Plakman et al. 2022 | Listed | Random Forest on GEE with Sentinel-1/2 for solar farms; support the optional Sentinel-1 branch and spectral-index features (NDVI, NDBI) |
| 24-25 | Prithvi-EO-2.0 (arXiv 2412.02732); Prithvi vs TerraMind benchmark (arXiv 2602.10720) | Listed | Foundation-model justification. We use TerraMind via EarthPV; Prithvi is a possible baseline if time permits |
| - | EarthPV (open-energy-transition/earthpv) | Checked from its code and docs, see TECHNICAL_REFERENCE section 5 | Primary detection reference; MIT code, Apache-2.0 weights, ODbL outputs |

## C. Websites and tools (from the list)

| Resource | Use |
| --- | --- |
| TransitionZero Solar Asset Mapper | Comparison overlay only (CC BY-NC) |
| Global Renewables Watch | Downloaded reference polygons |
| DeepSolar (Stanford), USPVDB, GEM Global Solar Power Tracker, WRI Resource Watch | Not used for Islamabad (US or utility-scale tracking); GEM could add named Pakistani utility plants later |
| MapScaping Solar Panel Finder, Open Climate Fix | Confirm OpenStreetMap is the open reference for PV; we read OSM directly |
| Global Solar Atlas | No unrestricted API (403 from this machine); layers may be downloaded manually from the site if its terms allow |
| PVGIS | Implemented (hourly ERA5 series and PVcalc validation) |
| Google Project Sunroof | UI reference: per-building potential panel (implemented as the building panel) |
| World Bank ENERGYDATA.INFO | Possible irradiation raster download for cross-checking |

## D. Implemented from this list so far

1. Published inventories (Kruitwagen, Global Renewables Watch, TZ-SAM) downloaded and clipped to Islamabad as a labelled reference layer with dates and licenses (see METHODOLOGY).
2. OpenStreetMap solar features for Islamabad read from the Geofabrik Pakistan extract (the public Overpass servers timed out) and stored as hand-mapped, observed existing PV, with the caveat that unmapped does not mean absent.
3. Published Islamabad rooftop figures (#1, #2) are shown as side-by-side references in the validation view, labelled as other studies' estimates with different scopes.
4. Two-branch design (large-array segmentation plus building-level classification) follows #11, #13 and EarthPV.
5. Roof-use scenarios (10-50% of suitable roof) follow #1 and are offered next to the geometric optimizer.
