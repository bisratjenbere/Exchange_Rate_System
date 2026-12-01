-- Migration 008: Fingerprint v4 - remove collection_date from hash
--
-- This migration prepares for recomputing fingerprints without collection_date.
-- The actual recomputation will happen via a Python script that imports the
-- new fingerprint.py logic.
--
-- Rationale:
-- Including collection_date in fingerprints caused the same rate scraped on
-- different days to have different hashes, preventing proper duplicate detection.
-- With this change, only the actual rate content determines the fingerprint.

-- Backup existing v3 fingerprints
CREATE TABLE IF NOT EXISTS fingerprint_backup_v3 (
    observation_id  BIGINT PRIMARY KEY REFERENCES rate_observation(id),
    old_fingerprint CHAR(64),
    old_version     SMALLINT,
    backed_up_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Insert backup of all current fingerprints
INSERT INTO fingerprint_backup_v3 (observation_id, old_fingerprint, old_version)
SELECT id, snapshot_fingerprint, 3
FROM rate_observation
WHERE snapshot_fingerprint IS NOT NULL
ON CONFLICT (observation_id) DO NOTHING;

-- Note: Run scripts/recompute_fingerprints_v4.py after this migration
-- to update all fingerprints to the new v4 format.
