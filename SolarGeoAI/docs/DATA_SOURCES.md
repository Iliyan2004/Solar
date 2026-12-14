# Data sources

Every source below was reached from this machine on 2026-11-11 unless stated. Licenses are recorded as the sources state them; they must be re-checked before any redistribution.

| Source | Used for | Access | Resolution / coverage | License as stated | Attribution to show |
| --- | --- | --- | --- | --- | --- |
| VIDA Open Buildings (Google Open Buildings + Microsoft Building Footprints) | Building footprints (Phase 1, in use) | `https://data.source.coop/vida/google-microsoft-open-buildings/geoparquet/by_country/country_iso=PAK/PAK.parquet`, HTTP range reads via DuckDB; bbox struct column filters | Footprint polygons from imagery; source confidence for Google rows, none for Microsoft rows | Google Open Buildings CC BY 4.0 / ODbL; Microsoft Building Footprints ODbL (confirm on source.coop before redistribution) | © VIDA / Google / Microsoft |
| geoBoundaries gbOpen PAK ADM1, release 9469f09 (year represented 2019) | Supported-region polygon (Islamabad Capital Territory, 892.9 km2 in UTM 43N) | GitHub raw file | Administrative boundary | API metadata states "Public Domain"; geoBoundaries asks for citation | geoBoundaries |
| OpenStreetMap tiles | Base map | `tile.openstreetmap.org` | Raster tiles | ODbL; tile usage policy applies (light use) | © OpenStreetMap contributors |
| Nominatim | Location search | `nominatim.openstreetmap.org`, proxied by the backend, 1 request/second, cached 1 h, generic User-Agent | Place names | ODbL | © OpenStreetMap contributors |
| Esri World Imagery tiles | Visual basemap only (user toggle) | ArcGIS tile service | Mixed | Esri terms: display only; not used for training or bulk extraction | Esri, Maxar, Earthstar Geographics |
| PVGIS v5.3 | Irradiance and PV simulation inputs (Phase 2/6) | Reachable, API answered 200 | Hourly, ERA5 / SARAH | European Commission JRC (check reuse terms when implemented) | © European Union, PVGIS |
| NASA POWER | Supplementary meteorology (Phase 2/6) | Reachable, API answered 200 | Climatology/daily/hourly | NASA open data | NASA POWER |
| Planetary Computer / CDSE / Earth Search STAC | Sentinel-2 L2A (Phase 4) | All answered 200 | 10-20 m | Copernicus Sentinel data terms | Contains modified Copernicus Sentinel data |
| Global Solar Atlas | PVOUT cross-check | API returned 403: no unrestricted public API | 250 m | World Bank / Solargis, CC BY 4.0 for the downloadable layers | Global Solar Atlas, Solargis |
| EarthPV v14 checkpoint | Large-array segmentation (Phase 4) | GitHub release `segmentation-model-v14-2026-10-23` | 10 m, 10 bands | Code MIT; weights Apache-2.0; outputs ODbL | EarthPV, Open Energy Transition |

## Findings that affect correctness

* VIDA's `boundary_id` column holds a region code shared by every building (one distinct value in 40,264 rows), so it is **not** a building identifier. SolarGeoAI derives `building_id = <source>:<md5 of 1e-7 degree snapped geometry>`.
* Pakistan's VIDA file mixes Google (confidence 0.78 on average in the Islamabad area) and Microsoft rows (no confidence). Overlapping footprints from the two sources are resolved by dropping the smaller one when more than 50% of it lies in the other; counts are stored in each acquisition job's result.
* Footprints are model-derived from satellite imagery, not a cadastral survey. Counts and areas are therefore estimates of the built environment.
