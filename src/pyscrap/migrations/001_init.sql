-- DDL only. db.migrate() owns the transaction and user_version.
-- Times are UTC ISO 8601 text (2026-12-14T07:00:00Z). key_usage.month is 2026-12.
-- Expected size: 300,000 to 7,000,000 request_log rows.

CREATE TABLE owner (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  password_hash TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE settings (
  name TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE api_keys (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  prefix TEXT NOT NULL,
  hash TEXT NOT NULL UNIQUE,
  monthly_quota INTEGER,
  max_concurrency INTEGER,
  created_at TEXT NOT NULL,
  revoked_at TEXT,
  last_used_at TEXT
);

CREATE TABLE key_usage (
  key_id INTEGER NOT NULL REFERENCES api_keys (id),
  month TEXT NOT NULL,
  count INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (key_id, month)
);

CREATE TABLE proxies (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  label TEXT NOT NULL,
  url_encrypted BLOB NOT NULL,
  display TEXT NOT NULL,
  country TEXT,
  premium INTEGER NOT NULL DEFAULT 0,
  enabled INTEGER NOT NULL DEFAULT 1,
  last_check_at TEXT,
  last_check_ok INTEGER,
  last_check_error TEXT,
  last_exit_ip TEXT,
  created_at TEXT NOT NULL
);

-- kind: ok, target_error, timeout, challenge, blocked, proxy_error.
CREATE TABLE request_log (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL,
  key_id INTEGER,
  key_label TEXT NOT NULL,
  host TEXT NOT NULL,
  url TEXT NOT NULL,
  render_js INTEGER NOT NULL,
  transport TEXT NOT NULL,
  proxy_id INTEGER,
  status INTEGER NOT NULL,
  kind TEXT NOT NULL,
  duration_ms INTEGER NOT NULL,
  bytes INTEGER NOT NULL,
  error TEXT
);

-- The hourly purge: WHERE created_at < ? ORDER BY created_at LIMIT 5000.
CREATE INDEX request_log_created ON request_log (created_at);

-- The log screen pages by keyset: WHERE <filter> AND id < ? ORDER BY id DESC LIMIT 50.
CREATE INDEX request_log_label ON request_log (key_label, id);
CREATE INDEX request_log_host ON request_log (host, id);

-- Errors only. The query must use the literal status >= 400, not a bound value,
-- or SQLite cannot use this partial index.
CREATE INDEX request_log_err ON request_log (id) WHERE status >= 400;
