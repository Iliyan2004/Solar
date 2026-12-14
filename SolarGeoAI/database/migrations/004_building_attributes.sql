-- OSM supplies descriptive tags (building type, levels, name) that VIDA does not.
ALTER TABLE buildings ADD COLUMN attributes JSONB NOT NULL DEFAULT '{}';
