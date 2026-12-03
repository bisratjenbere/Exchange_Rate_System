-- Migration 009: Fingerprint v5 — restore collection_date in hash
--
-- Root cause of production bug (2026-12-02):
--   Migration 008 removed collection_date from the fingerprint hash (v4).
--   Same rate scraped on two different days produced identical hashes.
--   find_by_fingerprint() matched yesterday's row → "duplicate" → accepted=0
--   for every bank that didn't change rates overnight.
--
-- Fix: collection_date is back in the hash (v5).
--   Cross-day same-rate now falls through to find_current_by_logical_key
--   → "changed" → old row demoted, new row inserted with today's fetched_at.
--
-- This migration only backs up v4 fingerprints for rollback safety.
-- No fingerprint recomputation needed — existing rows are not touched.
-- The fix takes effect on the next collection run automatically.

CREATE TABLE IF NOT EXISTS fingerprint_backup_v4 (
    observation_id  BIGINT PRIMARY KEY REFERENCES rate_observation(id),
    old_fingerprint CHAR(64),
    old_version     SMALLINT,
    backed_up_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO fingerprint_backup_v4 (observation_id, old_fingerprint, old_version)
SELECT id, snapshot_fingerprint, fingerprint_version
FROM rate_observation
WHERE snapshot_fingerprint IS NOT NULL
  AND fingerprint_version = 4
ON CONFLICT (observation_id) DO NOTHING;
