-- Private operational queue only. No copy of existing publication records.
CREATE TABLE IF NOT EXISTS suggestions (
  id TEXT PRIMARY KEY,
  url TEXT NOT NULL UNIQUE,
  comment TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','rejected')),
  reviewed_at INTEGER,
  reviewed_by TEXT
);
CREATE INDEX IF NOT EXISTS suggestions_status_date ON suggestions(status,created_at DESC,id);
CREATE TABLE IF NOT EXISTS rate_buckets (
  key TEXT PRIMARY KEY,
  count INTEGER NOT NULL,
  expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS rate_expiry ON rate_buckets(expires);
