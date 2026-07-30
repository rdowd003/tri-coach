-- Triathlon training data schema
-- Two layers: raw_* tables capture Garmin's data as-is, derived views/tables compute training metrics

-- ============================================================================
-- RAW LAYER: faithful to what Garmin returns
-- ============================================================================

CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS derived;
CREATE SCHEMA IF NOT EXISTS planning;

-- Activities pulled from Garmin Connect
CREATE TABLE IF NOT EXISTS raw.activities (
    activity_id          BIGINT PRIMARY KEY,
    activity_name        TEXT,
    activity_type        TEXT NOT NULL,          -- 'running', 'cycling', 'lap_swimming', 'strength_training', etc.
    start_time_local     TIMESTAMP NOT NULL,
    start_time_gmt       TIMESTAMP NOT NULL,
    duration_sec         DOUBLE PRECISION,
    elapsed_duration_sec DOUBLE PRECISION,
    moving_duration_sec  DOUBLE PRECISION,
    distance_m           DOUBLE PRECISION,
    avg_hr               INTEGER,
    max_hr               INTEGER,
    avg_speed_mps        DOUBLE PRECISION,       -- meters per second
    max_speed_mps        DOUBLE PRECISION,
    avg_power_w          DOUBLE PRECISION,       -- bike power if available
    max_power_w          DOUBLE PRECISION,
    normalized_power_w   DOUBLE PRECISION,
    avg_cadence          DOUBLE PRECISION,       -- rpm bike, spm run, strokes/min swim
    avg_swim_cadence     DOUBLE PRECISION,
    total_strokes        INTEGER,
    swim_pool_length_m   DOUBLE PRECISION,
    calories             INTEGER,
    elevation_gain_m     DOUBLE PRECISION,
    training_load        DOUBLE PRECISION,       -- Garmin's load number
    training_effect      DOUBLE PRECISION,
    anaerobic_effect     DOUBLE PRECISION,
    raw_payload          JSONB NOT NULL,         -- full Garmin response, for re-derivation later
    ingested_at          TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at           TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_activities_start_time ON raw.activities(start_time_local DESC);
CREATE INDEX IF NOT EXISTS idx_activities_type ON raw.activities(activity_type);
CREATE INDEX IF NOT EXISTS idx_activities_type_time ON raw.activities(activity_type, start_time_local DESC);

-- Daily wellness from Garmin (HRV, RHR, sleep, stress, body battery)
CREATE TABLE IF NOT EXISTS raw.daily_wellness (
    date                 DATE PRIMARY KEY,
    resting_hr           INTEGER,
    max_hr               INTEGER,
    avg_stress           INTEGER,
    max_stress           INTEGER,
    body_battery_high    INTEGER,
    body_battery_low     INTEGER,
    sleep_total_sec      INTEGER,
    sleep_deep_sec       INTEGER,
    sleep_rem_sec        INTEGER,
    sleep_light_sec      INTEGER,
    sleep_awake_sec      INTEGER,
    sleep_score          INTEGER,
    hrv_overnight_avg_ms DOUBLE PRECISION,        -- the key recovery metric
    hrv_status           TEXT,                    -- 'balanced', 'low', 'unbalanced', 'poor'
    training_readiness   INTEGER,                 -- 0-100, Garmin's number
    raw_payload          JSONB NOT NULL,
    ingested_at          TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at           TIMESTAMP NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- DERIVED LAYER: computed training metrics
-- ============================================================================

-- Normalized sport classification (Garmin's activity_type values are messy)
CREATE TABLE IF NOT EXISTS derived.activity_sport (
    activity_id BIGINT PRIMARY KEY REFERENCES raw.activities(activity_id) ON DELETE CASCADE,
    sport       TEXT NOT NULL,                    -- 'swim', 'bike', 'run', 'strength', 'other'
    subtype     TEXT,                             -- 'pool', 'open_water', 'trainer', 'road', 'treadmill', etc.
    is_brick    BOOLEAN DEFAULT FALSE,
    computed_at TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Estimated Training Stress Score (TSS) per activity
-- Computed from power (bike), pace (run), or duration*intensity (swim)
CREATE TABLE IF NOT EXISTS derived.activity_tss (
    activity_id BIGINT PRIMARY KEY REFERENCES raw.activities(activity_id) ON DELETE CASCADE,
    tss         DOUBLE PRECISION NOT NULL,
    method      TEXT NOT NULL,                    -- 'power', 'hr', 'pace', 'duration_estimate'
    computed_at TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Daily training load summary (one row per day)
-- This drives CTL/ATL/TSB
CREATE TABLE IF NOT EXISTS derived.daily_load (
    date           DATE PRIMARY KEY,
    tss_total      DOUBLE PRECISION NOT NULL DEFAULT 0,
    tss_swim       DOUBLE PRECISION NOT NULL DEFAULT 0,
    tss_bike       DOUBLE PRECISION NOT NULL DEFAULT 0,
    tss_run        DOUBLE PRECISION NOT NULL DEFAULT 0,
    tss_strength   DOUBLE PRECISION NOT NULL DEFAULT 0,
    tss_other      DOUBLE PRECISION NOT NULL DEFAULT 0,
    duration_total_sec INTEGER NOT NULL DEFAULT 0,
    activity_count INTEGER NOT NULL DEFAULT 0,
    computed_at    TIMESTAMP NOT NULL DEFAULT NOW()
);

-- CTL (chronic), ATL (acute), TSB (balance) — fitness/fatigue model
CREATE TABLE IF NOT EXISTS derived.fitness_balance (
    date          DATE PRIMARY KEY,
    ctl           DOUBLE PRECISION NOT NULL,      -- 42-day EWMA of TSS (fitness)
    atl           DOUBLE PRECISION NOT NULL,      -- 7-day EWMA of TSS (fatigue)
    tsb           DOUBLE PRECISION NOT NULL,      -- ctl - atl (form, freshness)
    ctl_swim      DOUBLE PRECISION,
    ctl_bike      DOUBLE PRECISION,
    ctl_run       DOUBLE PRECISION,
    computed_at   TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Weekly summary (ISO weeks)
-- Rebuilt from daily_load; useful for dashboards and the planner
CREATE TABLE IF NOT EXISTS derived.weekly_summary (
    iso_year    INTEGER NOT NULL,
    iso_week    INTEGER NOT NULL,
    week_start  DATE NOT NULL,
    tss_total   DOUBLE PRECISION NOT NULL DEFAULT 0,
    tss_swim    DOUBLE PRECISION NOT NULL DEFAULT 0,
    tss_bike    DOUBLE PRECISION NOT NULL DEFAULT 0,
    tss_run     DOUBLE PRECISION NOT NULL DEFAULT 0,
    tss_strength DOUBLE PRECISION NOT NULL DEFAULT 0,
    duration_total_sec INTEGER NOT NULL DEFAULT 0,
    swim_distance_m   DOUBLE PRECISION DEFAULT 0,
    bike_duration_sec INTEGER DEFAULT 0,
    run_distance_m    DOUBLE PRECISION DEFAULT 0,
    activity_count    INTEGER NOT NULL DEFAULT 0,
    quality_session_count INTEGER NOT NULL DEFAULT 0,
    computed_at TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (iso_year, iso_week)
);

-- ============================================================================
-- PLANNING LAYER: what we PLAN to do (populated by the planner, not ingest)
-- Phase 0 just creates the table; Phase 2 fills it in
-- ============================================================================

CREATE TABLE IF NOT EXISTS planning.planned_workouts (
    id              SERIAL PRIMARY KEY,
    planned_date    DATE NOT NULL,
    sport           TEXT NOT NULL,
    workout_id      TEXT NOT NULL,                -- references library yaml file id
    workout_name    TEXT NOT NULL,
    focus           TEXT,
    duration_min    INTEGER,
    distance_m      DOUBLE PRECISION,
    estimated_tss   DOUBLE PRECISION,
    rendered_yaml   JSONB NOT NULL,               -- snapshot of workout at plan time, with thresholds resolved
    garmin_workout_id BIGINT,                     -- if pushed to Garmin, the ID returned
    status          TEXT NOT NULL DEFAULT 'planned',  -- planned | pushed | completed | skipped | swapped
    completed_activity_id BIGINT REFERENCES raw.activities(activity_id),
    notes           TEXT,
    created_at      TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_planned_date ON planning.planned_workouts(planned_date);
CREATE INDEX IF NOT EXISTS idx_planned_status ON planning.planned_workouts(status);

-- ============================================================================
-- USEFUL VIEWS
-- ============================================================================

-- Activities with normalized sport and TSS in one query (convenience for analysis)
CREATE OR REPLACE VIEW derived.activities_enriched AS
SELECT
    a.activity_id,
    a.activity_name,
    a.activity_type AS garmin_type,
    s.sport,
    s.subtype,
    s.is_brick,
    a.start_time_local,
    DATE(a.start_time_local) AS activity_date,
    a.duration_sec,
    a.distance_m,
    a.avg_hr,
    a.max_hr,
    a.avg_power_w,
    a.normalized_power_w,
    a.avg_cadence,
    t.tss,
    t.method AS tss_method
FROM raw.activities a
LEFT JOIN derived.activity_sport s ON a.activity_id = s.activity_id
LEFT JOIN derived.activity_tss t ON a.activity_id = t.activity_id;

-- Latest fitness state (most recent fitness_balance row)
CREATE OR REPLACE VIEW derived.current_fitness AS
SELECT *
FROM derived.fitness_balance
ORDER BY date DESC
LIMIT 1;

COMMENT ON SCHEMA raw IS 'Raw Garmin data, as-ingested. Re-derivable from JSONB if schema evolves.';
COMMENT ON SCHEMA derived IS 'Computed training metrics. Can be rebuilt from raw.';
COMMENT ON SCHEMA planning IS 'What the planner has scheduled. Persisted plans, push status, completion linkage.';
