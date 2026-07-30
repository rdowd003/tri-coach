"""SQL statements shared between ingest modules.

Kept separate from the modules that import Garmin client code so that
fit-file ingest (which doesn't need Garmin at all) can use the same UPSERT
statements without pulling in the network dependencies.
"""

from sqlalchemy import text


UPSERT_ACTIVITY_SQL = text("""
    INSERT INTO raw.activities (
        activity_id, activity_name, activity_type,
        start_time_local, start_time_gmt,
        duration_sec, elapsed_duration_sec, moving_duration_sec,
        distance_m, avg_hr, max_hr,
        avg_speed_mps, max_speed_mps,
        avg_power_w, max_power_w, normalized_power_w,
        avg_cadence, avg_swim_cadence, total_strokes,
        swim_pool_length_m, calories, elevation_gain_m,
        training_load, training_effect, anaerobic_effect,
        activity_notes, garmin_feel_raw, garmin_rpe_raw, rpe_1to10, feel_label,
        planned_workout_id,
        raw_payload, updated_at
    ) VALUES (
        :activity_id, :activity_name, :activity_type,
        :start_time_local, :start_time_gmt,
        :duration_sec, :elapsed_duration_sec, :moving_duration_sec,
        :distance_m, :avg_hr, :max_hr,
        :avg_speed_mps, :max_speed_mps,
        :avg_power_w, :max_power_w, :normalized_power_w,
        :avg_cadence, :avg_swim_cadence, :total_strokes,
        :swim_pool_length_m, :calories, :elevation_gain_m,
        :training_load, :training_effect, :anaerobic_effect,
        :activity_notes, :garmin_feel_raw, :garmin_rpe_raw, :rpe_1to10, :feel_label,
        :planned_workout_id,
        CAST(:raw_payload AS JSONB), NOW()
    )
    ON CONFLICT (activity_id) DO UPDATE SET
        activity_name = EXCLUDED.activity_name,
        activity_type = EXCLUDED.activity_type,
        duration_sec = EXCLUDED.duration_sec,
        distance_m = EXCLUDED.distance_m,
        avg_hr = EXCLUDED.avg_hr,
        max_hr = EXCLUDED.max_hr,
        avg_power_w = EXCLUDED.avg_power_w,
        normalized_power_w = EXCLUDED.normalized_power_w,
        training_load = EXCLUDED.training_load,
        activity_notes = COALESCE(EXCLUDED.activity_notes, raw.activities.activity_notes),
        garmin_feel_raw = COALESCE(EXCLUDED.garmin_feel_raw, raw.activities.garmin_feel_raw),
        garmin_rpe_raw = COALESCE(EXCLUDED.garmin_rpe_raw, raw.activities.garmin_rpe_raw),
        rpe_1to10 = COALESCE(EXCLUDED.rpe_1to10, raw.activities.rpe_1to10),
        feel_label = COALESCE(EXCLUDED.feel_label, raw.activities.feel_label),
        planned_workout_id = COALESCE(EXCLUDED.planned_workout_id, raw.activities.planned_workout_id),
        raw_payload = EXCLUDED.raw_payload,
        updated_at = NOW()
""")


UPSERT_SPORT_SQL = text("""
    INSERT INTO derived.activity_sport (activity_id, sport, subtype)
    VALUES (:activity_id, :sport, :subtype)
    ON CONFLICT (activity_id) DO UPDATE SET
        sport = EXCLUDED.sport,
        subtype = EXCLUDED.subtype,
        computed_at = NOW()
""")
