CREATE TABLE IF NOT EXISTS proposals (
  id TEXT PRIMARY KEY, url TEXT UNIQUE NOT NULL, comment TEXT NOT NULL, created INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', result TEXT
);
CREATE TABLE IF NOT EXISTS operations (
  id TEXT PRIMARY KEY, author TEXT NOT NULL, proposal TEXT, created INTEGER NOT NULL, kind TEXT NOT NULL,
  payload TEXT NOT NULL, comment TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
  result TEXT, prepared TEXT, next_attempt INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS operation_queue ON operations(status,next_attempt,created);
CREATE TABLE IF NOT EXISTS drafts (
  id TEXT PRIMARY KEY, content TEXT NOT NULL, modified INTEGER NOT NULL, author TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rate (
  id TEXT PRIMARY KEY, expires INTEGER NOT NULL, count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT OR IGNORE INTO settings VALUES ('lease','0'),('autopublish','0');
