CREATE INDEX IF NOT EXISTS optimized_layouts_job_idx ON optimized_layouts (job_id);
CREATE INDEX IF NOT EXISTS optimized_layouts_building_idx ON optimized_layouts (building_id);
CREATE INDEX IF NOT EXISTS candidate_panels_building_idx ON candidate_panels (building_id);
