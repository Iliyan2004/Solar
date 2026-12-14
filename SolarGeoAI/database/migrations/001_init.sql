-- SolarGeoAI initial schema. All geometries stored in EPSG:4326 (SRID 4326);
-- metric quantities (areas, setbacks) are computed in a projected UTM CRS and stored as numbers.
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE study_areas (
    id            BIGSERIAL PRIMARY KEY,
    name          TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('user_aoi', 'preset', 'region')),
    geom          geometry(Polygon, 4326) NOT NULL,
    area_km2      DOUBLE PRECISION NOT NULL CHECK (area_km2 > 0),
    utm_epsg      INTEGER NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX study_areas_geom_gix ON study_areas USING GIST (geom);

-- Which 0.02 degree tiles of which building source have been fetched, so remote sources
-- are only queried for tiles that are not in the database yet.
CREATE TABLE acquisition_tiles (
    source        TEXT NOT NULL,
    tile_x        INTEGER NOT NULL,
    tile_y        INTEGER NOT NULL,
    fetched_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    n_buildings   INTEGER NOT NULL,
    source_url    TEXT NOT NULL,
    PRIMARY KEY (source, tile_x, tile_y)
);

CREATE TABLE buildings (
    id               BIGSERIAL PRIMARY KEY,
    building_id      TEXT NOT NULL UNIQUE,          -- '<source>:<geometry hash>'
    source           TEXT NOT NULL,                 -- vida_google | vida_microsoft | overture | osm
    source_ref       TEXT,                          -- original identifier when the source has a unique one
    geom             geometry(Polygon, 4326) NOT NULL,
    area_m2          DOUBLE PRECISION NOT NULL CHECK (area_m2 >= 0),  -- geodesic-correct: computed in UTM
    centroid         geometry(Point, 4326) NOT NULL,
    confidence       DOUBLE PRECISION,              -- source confidence, null when the source has none
    provenance       JSONB NOT NULL,                -- dataset URL, retrieval time, processing version
    ingested_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX buildings_geom_gix ON buildings USING GIST (geom);
CREATE INDEX buildings_centroid_gix ON buildings USING GIST (centroid);

CREATE TABLE analysis_jobs (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    study_area_id  BIGINT REFERENCES study_areas(id) ON DELETE CASCADE,
    kind           TEXT NOT NULL,                   -- acquire_buildings | detect | resource | roofs | optimize ...
    status         TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    progress       DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 1),
    message        TEXT,
    params         JSONB NOT NULL DEFAULT '{}',
    result         JSONB,
    error          TEXT,
    attempts       INTEGER NOT NULL DEFAULT 0,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at     TIMESTAMPTZ,
    finished_at    TIMESTAMPTZ
);
CREATE INDEX analysis_jobs_area_idx ON analysis_jobs (study_area_id, kind);

CREATE TABLE satellite_imagery (
    id            BIGSERIAL PRIMARY KEY,
    collection    TEXT NOT NULL,
    item_id       TEXT NOT NULL,
    acquired_at   TIMESTAMPTZ NOT NULL,
    cloud_cover   DOUBLE PRECISION,
    footprint     geometry(Polygon, 4326) NOT NULL,
    cog_path      TEXT,
    bands         TEXT[] NOT NULL,
    crs           TEXT NOT NULL,
    resolution_m  DOUBLE PRECISION NOT NULL,
    license       TEXT NOT NULL,
    source_url    TEXT NOT NULL,
    metadata      JSONB NOT NULL DEFAULT '{}',
    UNIQUE (collection, item_id)
);
CREATE INDEX satellite_imagery_fp_gix ON satellite_imagery USING GIST (footprint);

CREATE TABLE model_versions (
    id               BIGSERIAL PRIMARY KEY,
    name             TEXT NOT NULL,
    task             TEXT NOT NULL,                 -- segmentation | roof_classification | capacity
    checkpoint_path  TEXT,
    sha256           TEXT,
    source           TEXT NOT NULL,
    license          TEXT,
    params           JSONB NOT NULL DEFAULT '{}',
    random_seed      INTEGER,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (name, task)
);

CREATE TABLE solar_training_labels (
    id             BIGSERIAL PRIMARY KEY,
    source         TEXT NOT NULL,                   -- osm | verified_manual | published_inventory
    source_ref     TEXT,
    geom           geometry(Geometry, 4326) NOT NULL,
    label          TEXT NOT NULL CHECK (label IN ('pv_positive', 'verified_negative', 'unlabelled')),
    placement      TEXT,                            -- rooftop | ground | unknown
    mapped_at      TIMESTAMPTZ,
    verified_by    TEXT,
    dataset_version TEXT NOT NULL,
    license        TEXT NOT NULL,
    tags           JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX solar_training_labels_gix ON solar_training_labels USING GIST (geom);

CREATE TABLE solar_detections (
    id                  BIGSERIAL PRIMARY KEY,
    study_area_id       BIGINT REFERENCES study_areas(id) ON DELETE CASCADE,
    branch              TEXT NOT NULL CHECK (branch IN ('large_array_segmentation', 'osm_mapped', 'verified')),
    geom                geometry(Geometry, 4326) NOT NULL,
    probability         DOUBLE PRECISION CHECK (probability BETWEEN 0 AND 1),
    area_m2             DOUBLE PRECISION,
    model_version_id    BIGINT REFERENCES model_versions(id),
    imagery_id          BIGINT REFERENCES satellite_imagery(id),
    observed_at         TIMESTAMPTZ,
    detected_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    verification_status TEXT NOT NULL CHECK (verification_status IN ('detected', 'verified', 'rejected', 'uncertain')),
    geometry_note       TEXT NOT NULL DEFAULT 'satellite-derived approximate geometry, not module footprint'
);
CREATE INDEX solar_detections_gix ON solar_detections USING GIST (geom);

CREATE TABLE rooftop_predictions (
    id                  BIGSERIAL PRIMARY KEY,
    building_id         BIGINT NOT NULL REFERENCES buildings(id) ON DELETE CASCADE,
    pv_probability      DOUBLE PRECISION NOT NULL CHECK (pv_probability BETWEEN 0 AND 1),
    predicted_class     TEXT NOT NULL,
    model_version_id    BIGINT NOT NULL REFERENCES model_versions(id),
    imagery_date        DATE NOT NULL,
    confidence_info     JSONB NOT NULL DEFAULT '{}',
    verification_status TEXT NOT NULL CHECK (verification_status IN ('detected', 'verified', 'rejected', 'uncertain')),
    UNIQUE (building_id, model_version_id)
);

CREATE TABLE solar_resources (
    id            BIGSERIAL PRIMARY KEY,
    location      geometry(Point, 4326) NOT NULL,
    elevation_m   DOUBLE PRECISION,
    provider      TEXT NOT NULL,                    -- pvgis | nasa_power | ...
    dataset       TEXT NOT NULL,                    -- e.g. PVGIS-ERA5
    period_start  DATE NOT NULL,
    period_end    DATE NOT NULL,
    annual        JSONB NOT NULL,                   -- annual summaries with units
    monthly       JSONB,
    hourly_path   TEXT,                             -- parquet file with hourly series
    units         JSONB NOT NULL,
    license       TEXT NOT NULL,
    source_url    TEXT NOT NULL,
    retrieved_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX solar_resources_gix ON solar_resources USING GIST (location);

CREATE TABLE existing_capacity (
    id               BIGSERIAL PRIMARY KEY,
    study_area_id    BIGINT REFERENCES study_areas(id) ON DELETE CASCADE,
    building_id      BIGINT REFERENCES buildings(id) ON DELETE CASCADE,
    detection_id     BIGINT REFERENCES solar_detections(id) ON DELETE CASCADE,
    method           TEXT NOT NULL,                 -- array_area | building_probability | osm_tagged | osm_area
    status           TEXT NOT NULL CHECK (status IN ('observed', 'estimated')),
    capacity_kwp     DOUBLE PRECISION NOT NULL CHECK (capacity_kwp >= 0),
    p05_kwp          DOUBLE PRECISION,
    p95_kwp          DOUBLE PRECISION,
    assumptions      JSONB NOT NULL DEFAULT '{}',
    computed_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE generation_estimates (
    id               BIGSERIAL PRIMARY KEY,
    study_area_id    BIGINT REFERENCES study_areas(id) ON DELETE CASCADE,
    building_id      BIGINT REFERENCES buildings(id) ON DELETE CASCADE,
    scope            TEXT NOT NULL CHECK (scope IN ('existing', 'additional', 'total')),
    mode             TEXT NOT NULL CHECK (mode IN ('rapid_annual', 'pvlib_hourly')),
    capacity_kwp_dc  DOUBLE PRECISION NOT NULL,
    annual_kwh_ac    DOUBLE PRECISION NOT NULL CHECK (annual_kwh_ac >= 0),
    monthly_kwh_ac   DOUBLE PRECISION[],
    specific_yield   DOUBLE PRECISION,              -- kWh per kWp per year (AC)
    capacity_factor  DOUBLE PRECISION,
    performance_ratio DOUBLE PRECISION,
    p05_kwh          DOUBLE PRECISION,
    p95_kwh          DOUBLE PRECISION,
    assumptions      JSONB NOT NULL,
    resource_id      BIGINT REFERENCES solar_resources(id),
    computed_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE roof_constraints (
    id                  BIGSERIAL PRIMARY KEY,
    building_id         BIGINT NOT NULL REFERENCES buildings(id) ON DELETE CASCADE,
    mode                TEXT NOT NULL CHECK (mode IN ('screening', 'detailed')),
    setback_m           DOUBLE PRECISION NOT NULL CHECK (setback_m >= 0),
    obstacle_fraction   DOUBLE PRECISION NOT NULL CHECK (obstacle_fraction BETWEEN 0 AND 1),
    roof_area_m2        DOUBLE PRECISION NOT NULL,
    existing_pv_area_m2 DOUBLE PRECISION,           -- NULL = unknown, never silently 0
    usable_area_m2      DOUBLE PRECISION NOT NULL,
    usable_geom         geometry(Geometry, 4326),
    obstacles_geom      geometry(Geometry, 4326),
    roof_tilt_deg       DOUBLE PRECISION,
    roof_azimuth_deg    DOUBLE PRECISION,
    suitability         TEXT NOT NULL,
    assumptions         JSONB NOT NULL,
    computed_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (building_id, mode, setback_m, obstacle_fraction)
);
CREATE INDEX roof_constraints_gix ON roof_constraints USING GIST (usable_geom);

CREATE TABLE optimized_layouts (
    id              BIGSERIAL PRIMARY KEY,
    scenario_id     UUID NOT NULL DEFAULT gen_random_uuid(),
    layout_id       UUID NOT NULL DEFAULT gen_random_uuid(),
    job_id          UUID REFERENCES analysis_jobs(id) ON DELETE CASCADE,
    building_id     BIGINT NOT NULL REFERENCES buildings(id) ON DELETE CASCADE,
    objective       TEXT NOT NULL CHECK (objective IN ('max_capacity', 'max_energy')),
    n_panels        INTEGER NOT NULL CHECK (n_panels >= 0),
    capacity_kwp_dc DOUBLE PRECISION NOT NULL,
    annual_kwh_ac   DOUBLE PRECISION NOT NULL,
    solver_status   TEXT NOT NULL,
    params          JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (layout_id)
);

CREATE TABLE candidate_panels (
    id                 BIGSERIAL PRIMARY KEY,
    panel_id           UUID NOT NULL DEFAULT gen_random_uuid(),
    layout_id          UUID NOT NULL REFERENCES optimized_layouts(layout_id) ON DELETE CASCADE,
    scenario_id        UUID NOT NULL,
    building_id        BIGINT NOT NULL REFERENCES buildings(id) ON DELETE CASCADE,
    geom               geometry(Polygon, 4326) NOT NULL,
    panel_length_m     DOUBLE PRECISION NOT NULL,
    panel_width_m      DOUBLE PRECISION NOT NULL,
    tilt_degrees       DOUBLE PRECISION NOT NULL,
    azimuth_degrees    DOUBLE PRECISION NOT NULL,
    rated_power_wp     DOUBLE PRECISION NOT NULL,
    estimated_annual_kwh DOUBLE PRECISION NOT NULL,
    selected           BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE INDEX candidate_panels_gix ON candidate_panels USING GIST (geom);
CREATE INDEX candidate_panels_layout_idx ON candidate_panels (layout_id);

CREATE TABLE validation_results (
    id               BIGSERIAL PRIMARY KEY,
    model_version_id BIGINT REFERENCES model_versions(id),
    dataset          TEXT NOT NULL,
    split            TEXT NOT NULL,
    stratum          TEXT NOT NULL DEFAULT 'all',
    metric           TEXT NOT NULL,
    value            DOUBLE PRECISION NOT NULL,
    n_samples        INTEGER NOT NULL,
    details          JSONB NOT NULL DEFAULT '{}',
    run_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
