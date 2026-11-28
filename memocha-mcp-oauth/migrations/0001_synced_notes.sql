-- Fresh installation only. Never drop a populated table.
-- After this, apply migrations/0002_pin_level.sql exactly once.
CREATE TABLE IF NOT EXISTS synced_notes (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  color TEXT NOT NULL DEFAULT '#FFF2B2',
  revision INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  deleted_at TEXT
);
