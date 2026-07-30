-- analytics.dim_workout_library
-- Snapshot of the YAML workout library. Loaded by `tri analytics rebuild`
-- from the library/ folder. Lets fct_workouts join on planned_workout_id
-- without needing to load YAML in pure-SQL queries.

DROP TABLE IF EXISTS analytics.dim_workout_library CASCADE;

CREATE TABLE analytics.dim_workout_library (
    workout_id          TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    sport               TEXT NOT NULL,
    focus               TEXT,
    secondary_focus     TEXT[],
    duration_min        NUMERIC(6,1),
    estimated_tss       NUMERIC(6,1),
    total_distance_m    NUMERIC(8,1),
    phase_fit           TEXT[],
    is_test             BOOLEAN DEFAULT FALSE,
    is_race_sim         BOOLEAN DEFAULT FALSE,
    test_variant        TEXT,
    tags                TEXT[],
    created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

COMMENT ON TABLE analytics.dim_workout_library IS
    'Materialized snapshot of the YAML workout library. Rebuilt on each `tri analytics rebuild` from library/*.yaml.';
