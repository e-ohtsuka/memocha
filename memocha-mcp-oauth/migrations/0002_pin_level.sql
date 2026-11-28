-- MemoCha v0.7.10: apply once to the existing D1 database.
ALTER TABLE synced_notes ADD COLUMN pin_level INTEGER NOT NULL DEFAULT 0 CHECK(pin_level IN (0,1,2));
