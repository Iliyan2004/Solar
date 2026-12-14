-- Existing PV: hand-mapped (OpenStreetMap) installations stored as observations, with provenance.
ALTER TABLE solar_detections
    ADD COLUMN source_dataset TEXT,
    ADD COLUMN attributes JSONB NOT NULL DEFAULT '{}';
CREATE INDEX solar_detections_branch_idx ON solar_detections (branch);

ALTER TABLE existing_capacity ADD COLUMN job_id UUID REFERENCES analysis_jobs(id) ON DELETE CASCADE;
CREATE INDEX existing_capacity_area_idx ON existing_capacity (study_area_id);
CREATE INDEX existing_capacity_det_idx ON existing_capacity (detection_id);

ALTER TABLE roof_constraints ADD COLUMN existing_pv_status TEXT NOT NULL DEFAULT 'unknown'
    CHECK (existing_pv_status IN ('mapped', 'unknown'));
