-- 自動更新の排他・実行済み時刻・管理対象を1行に記録する。
CREATE TABLE IF NOT EXISTS weather_update_state (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  lease_token TEXT,
  lease_until INTEGER NOT NULL DEFAULT 0,
  last_slot INTEGER NOT NULL DEFAULT -1,
  note_id TEXT,
  content_hash TEXT
);

-- 対象付箋だけを索引に入れ、通常の付箋を全件走査しない。
CREATE INDEX IF NOT EXISTS synced_notes_hiroshima_weather
  ON synced_notes(title) WHERE title GLOB '広島市｜週間天気*';
