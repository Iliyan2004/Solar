-- Precomputed region-level answers (inventory, provinces, comparisons) with provenance, so the dashboard never recomputes
-- minutes-long national jobs and never shows a number without its source.
CREATE TABLE regional_summaries (
    id           BIGSERIAL PRIMARY KEY,
    key          TEXT NOT NULL,                  -- e.g. pakistan_provinces, islamabad_inventory
    payload      JSONB NOT NULL,
    provenance   JSONB NOT NULL,
    computed_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX regional_summaries_key_idx ON regional_summaries (key, computed_at DESC);
