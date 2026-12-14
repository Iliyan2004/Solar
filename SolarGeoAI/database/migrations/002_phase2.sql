-- Phase 2: screening-level rooftop potential and solar resource bookkeeping.

-- Potential is kept apart from existing and optimized quantities so they are never merged.
ALTER TABLE generation_estimates DROP CONSTRAINT generation_estimates_scope_check;
ALTER TABLE generation_estimates ADD CONSTRAINT generation_estimates_scope_check
    CHECK (scope IN ('existing', 'screening_potential', 'optimized_additional', 'total'));

ALTER TABLE generation_estimates
    ADD COLUMN job_id UUID REFERENCES analysis_jobs(id) ON DELETE CASCADE,
    ADD COLUMN capacity_p05_kwp DOUBLE PRECISION,
    ADD COLUMN capacity_p95_kwp DOUBLE PRECISION,
    ADD COLUMN p50_kwh DOUBLE PRECISION;
CREATE INDEX generation_estimates_scope_idx ON generation_estimates (study_area_id, scope, building_id);

ALTER TABLE roof_constraints
    ADD COLUMN job_id UUID REFERENCES analysis_jobs(id) ON DELETE CASCADE,
    ADD COLUMN candidate BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX roof_constraints_job_idx ON roof_constraints (job_id);

-- A roof analysis can be re-run with different parameters; keep one row per building per job.
-- (PostgreSQL truncates long auto-generated constraint names, so look the name up.)
DO $$
DECLARE c text;
BEGIN
    SELECT conname INTO c FROM pg_constraint WHERE conrelid = 'roof_constraints'::regclass AND contype = 'u';
    IF c IS NOT NULL THEN
        EXECUTE 'ALTER TABLE roof_constraints DROP CONSTRAINT ' || quote_ident(c);
    END IF;
END $$;
ALTER TABLE roof_constraints ADD CONSTRAINT roof_constraints_job_building_uq UNIQUE (job_id, building_id);

ALTER TABLE solar_resources ADD COLUMN study_area_id BIGINT REFERENCES study_areas(id) ON DELETE CASCADE;
CREATE INDEX solar_resources_area_idx ON solar_resources (study_area_id);
