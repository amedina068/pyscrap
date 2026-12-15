-- DDL only. db.migrate() owns the transaction and user_version.
-- The latency of the last proxy test, in ms (PRD T-093).
ALTER TABLE proxies ADD COLUMN last_check_latency_ms INTEGER;
