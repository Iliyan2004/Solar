# Environment audit

Audit date: 2026-11-11. Measured on the development workstation; nothing here is assumed.

| Item | Result |
| --- | --- |
| OS | Windows 11 Home 10.0.26300 |
| CPU | AMD Ryzen 7 7445HS, 6 cores / 12 threads |
| RAM | 31.2 GB total (about 12 GB free at audit time) |
| Disk (C:) | 65.5 GB free |
| GPU | NVIDIA GeForce RTX 4050 Laptop, 6 GB VRAM, driver 621.01 (CUDA UMD 13.5). About 2.2 GB VRAM and most compute were in use by two other Python processes at audit time, so GPU inference must tolerate sharing. Integrated AMD Radeon 740M is not usable for CUDA. |
| Python | 3.12.10 (system) |
| Node.js / npm | 24.19.0 / 11.17.0 |
| Git | 2.55.0 |
| uv | present |
| Docker | **not installed** |
| PostgreSQL / PostGIS | **not installed** system-wide |
| GDAL (CLI) | **not installed** system-wide |
| Internet | working (PyPI, GitHub, Hugging Face, Copernicus, Planetary Computer, AWS) |

## Data-source reachability (probed 2026-11-11)

| Source | Result |
| --- | --- |
| EarthPV GitHub repo | reachable, cloned to `external/earthpv` (MIT code) |
| PVGIS v5.3 API | 200 |
| NASA POWER API | 200 |
| Microsoft Planetary Computer STAC | 200 |
| Copernicus Data Space STAC | 200 |
| Element84 Earth Search STAC | 200 |
| Overture Maps S3 | 200 |
| VIDA Open Buildings (source.coop) | file exists, 9.3 GB Pakistan GeoParquet; **requests without a User-Agent are rejected** |
| Nominatim | 200 |
| Hugging Face (TerraMind) | 200 |
| Overpass (overpass-api.de) | timed out; `maps.mail.ru` mirror answers |
| Global Solar Atlas API | 403 (no public unrestricted API; see DATA_SOURCES.md) |

## Decisions that follow

* **No Docker.** PostGIS and GDAL are installed with micromamba (conda-forge) into `C:\sgai\env`, which keeps the real PostgreSQL/PostGIS requirement without admin rights or Docker. `docker-compose.yml` is still provided for machines that have Docker.
* **Heavy files live outside OneDrive.** The project folder syncs to OneDrive, so the conda environment, PostgreSQL data directory, raw downloads and rasters live under `C:\sgai\` (`SGAI_HOME`). Code and documentation stay in the project folder.
* **GPU is optional.** CPU fallback is implemented for every stage; the RTX 4050 (6 GB) is used for TerraMind-tiny inference when free memory allows (the published EarthPV model needs about 6 GB for training and less for inference).
* **Windows.** EarthPV documents Linux + pixi. Its code is used as a reference and its checkpoint is loaded through our own inference wrapper, not by running its pixi workflow.
