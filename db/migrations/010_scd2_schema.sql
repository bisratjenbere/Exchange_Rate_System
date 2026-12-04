-- Migration 010: SCD Type 2 schema
-- Replaces the over-engineered rate_observation table with a clean
-- slowly-changing dimension model. valid_from/valid_until replace
-- is_current, fingerprint, logical_key, identity_status, version_number,
-- supersedes_id, change_review_status and all related complexity.

-- ── 1. Rename old table (preserve data for backfill) ─────────────────────────
-- Guard: only rename if rate_observation_legacy does not already exist
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_class
        WHERE relname = 'rate_observation_legacy'
          AND relnamespace = 'public'::regnamespace
    ) THEN
        ALTER TABLE rate_observation RENAME TO rate_observation_legacy;
    END IF;
END;
$$;

-- Drop indexes that reference the old table name (they follow the rename,
-- but we drop them explicitly to keep things clean before the backfill)
DROP INDEX IF EXISTS uq_one_current_per_logical_key;
DROP INDEX IF EXISTS uq_version_per_logical_key;
DROP INDEX IF EXISTS uq_one_current_per_source_currency_category;
DROP INDEX IF EXISTS idx_obs_source_date;
DROP INDEX IF EXISTS idx_obs_run;
DROP INDEX IF EXISTS idx_obs_logical_key;
DROP INDEX IF EXISTS idx_obs_is_current;
DROP INDEX IF EXISTS idx_rate_observation_current_source_curr;

-- ── 2. New clean table ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS rate_observation (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id           BIGINT          NOT NULL REFERENCES rate_source(id),
    collection_run_id   BIGINT          REFERENCES collection_run(id),
    currency_code       VARCHAR(20)     NOT NULL,
    category            VARCHAR(30)     NOT NULL
                        CHECK (category IN
                               ('cash','transactional','weighted_average','indicative_reference')),
    buying_rate         NUMERIC(24,10)  CHECK (buying_rate  IS NULL OR buying_rate  > 0),
    selling_rate        NUMERIC(24,10)  CHECK (selling_rate IS NULL OR selling_rate > 0),
    CHECK (buying_rate IS NOT NULL OR selling_rate IS NOT NULL),
    valid_from          DATE            NOT NULL,
    valid_until         DATE,           -- NULL means this is the current row
    CHECK (valid_until IS NULL OR valid_until > valid_from),
    is_fallback         BOOLEAN         NOT NULL DEFAULT FALSE,
    fetched_at          TIMESTAMPTZ     NOT NULL,
    validation_status   VARCHAR(20)     NOT NULL DEFAULT 'validated'
                        CHECK (validation_status IN ('validated','warning','rejected'))
);

-- One open (current) row per source+currency+category
CREATE UNIQUE INDEX IF NOT EXISTS uq_one_current_per_source_currency_category
    ON rate_observation (source_id, currency_code, category)
    WHERE valid_until IS NULL;

-- Fast lookup for current rates
CREATE INDEX IF NOT EXISTS idx_obs_current
    ON rate_observation (source_id, currency_code, category)
    WHERE valid_until IS NULL;

-- Fast historical range queries
CREATE INDEX IF NOT EXISTS idx_obs_valid_range
    ON rate_observation (source_id, currency_code, valid_from, valid_until);

-- Fast run lookup
CREATE INDEX IF NOT EXISTS idx_obs_run
    ON rate_observation (collection_run_id);

-- ── 3. Backfill from legacy table ────────────────────────────────────────────
-- Strategy: for each (source_id, source_currency_code, category_id) group,
-- order rows by effective_date ASC. Each distinct rate value gets one SCD2 row.
-- valid_from  = the effective_date of that rate
-- valid_until = the effective_date of the next different rate (NULL for last)

DO $$
BEGIN
  IF EXISTS (
      SELECT 1 FROM pg_class
      WHERE relname = 'rate_observation_legacy'
        AND relnamespace = 'public'::regnamespace
  ) AND NOT EXISTS (SELECT 1 FROM rate_observation LIMIT 1) THEN

    INSERT INTO rate_observation (
        source_id, collection_run_id, currency_code, category,
        buying_rate, selling_rate,
        valid_from, valid_until,
        is_fallback, fetched_at, validation_status
    )
WITH ordered AS (
    -- One row per (source, currency, category, effective_date) keeping the
    -- most recently fetched version of that day's rate
    SELECT DISTINCT ON (
        l.source_id,
        l.source_currency_code,
        rc.code,
        l.effective_date
    )
        l.source_id,
        l.collection_run_id,
        l.source_currency_code                          AS currency_code,
        rc.code                                         AS category,
        l.buying_rate,
        l.selling_rate,
        COALESCE(l.effective_date, l.fetched_at::date)  AS valid_from,
        l.is_fallback,
        l.fetched_at,
        l.validation_status
    FROM rate_observation_legacy l
    JOIN rate_category rc ON rc.id = l.category_id
    WHERE l.validation_status != 'rejected'
      AND l.identity_status   != 'ambiguous'
      AND l.category_id IS NOT NULL
    ORDER BY
        l.source_id,
        l.source_currency_code,
        rc.code,
        l.effective_date,
        l.fetched_at DESC
),
-- Collapse consecutive rows with identical rates into a single SCD2 period
deduped AS (
    SELECT *,
        -- Mark rows where the rate changed vs the previous row in the same group
        CASE WHEN LAG(buying_rate)  OVER w IS DISTINCT FROM buying_rate
              OR  LAG(selling_rate) OVER w IS DISTINCT FROM selling_rate
             THEN 1 ELSE 0
        END AS rate_changed
    FROM ordered
    WINDOW w AS (
        PARTITION BY source_id, currency_code, category
        ORDER BY valid_from
    )
),
-- Keep only the first row of each identical-rate run
periods AS (
    SELECT *,
        SUM(rate_changed) OVER (
            PARTITION BY source_id, currency_code, category
            ORDER BY valid_from
            ROWS UNBOUNDED PRECEDING
        ) AS period_id
    FROM deduped
),
-- One row per period: valid_from = first day of period
collapsed AS (
    SELECT DISTINCT ON (source_id, currency_code, category, period_id)
        source_id, collection_run_id, currency_code, category,
        buying_rate, selling_rate,
        valid_from, is_fallback, fetched_at, validation_status, period_id
    FROM periods
    ORDER BY source_id, currency_code, category, period_id, valid_from
)
SELECT
    c.source_id,
    c.collection_run_id,
    c.currency_code,
    c.category,
    c.buying_rate,
    c.selling_rate,
    c.valid_from,
    -- valid_until = start of the next period (NULL for the last/current period)
    LEAD(c.valid_from) OVER (
        PARTITION BY c.source_id, c.currency_code, c.category
        ORDER BY c.period_id
    )                                                   AS valid_until,
    c.is_fallback,
    c.fetched_at,
    c.validation_status
FROM collapsed c
    ;
  END IF;
END;
$$;

-- ── 4. Drop change_candidate (no longer needed) ───────────────────────────────
DROP TABLE IF EXISTS change_candidate;
