-- DDL only. db.migrate() owns the transaction and user_version.
-- The latency of the last proxy test, in ms.
ALTER TABLE proxies ADD COLUMN last_check_latency_ms INTEGER;
