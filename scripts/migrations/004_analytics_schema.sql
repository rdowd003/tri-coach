-- Phase 1.6 — Analytics layer
-- Run via: docker compose exec -T postgres psql -U tri -d tri_coach < scripts/migrations/004_analytics_schema.sql
--
-- Creates the `analytics` schema. Tables inside it are managed by the
-- `tri analytics rebuild` command, which drops and recreates them on each run.
-- The mart is throwaway — truth lives in raw.* and derived.*.

CREATE SCHEMA IF NOT EXISTS analytics;

COMMENT ON SCHEMA analytics IS
    'Denormalized analytics tables for reporting and notebooks. Rebuilt from raw + derived via `tri analytics rebuild`. Safe to drop and recreate.';
