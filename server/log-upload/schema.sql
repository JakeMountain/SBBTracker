-- One row per uploaded gzip part. A game log is usually one part; a log bundle can be several.
CREATE TABLE IF NOT EXISTS uploads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  received_at TEXT NOT NULL,
  kind TEXT NOT NULL,            -- 'game' (one finished game) or 'bundle' (logs sent from the Help menu)
  tracker_version TEXT NOT NULL,
  client_id TEXT NOT NULL,       -- random id made by each install; lets a user's data be found and deleted
  ref TEXT NOT NULL,             -- hashed game id, or the bundle id shown to the user
  name TEXT NOT NULL,            -- file name within the upload, e.g. Player.log
  part INTEGER NOT NULL,
  parts INTEGER NOT NULL,
  ip_hash TEXT NOT NULL,         -- salted hash, only for rate limiting
  size INTEGER NOT NULL,
  body BLOB NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uploads_dedupe ON uploads (client_id, kind, ref, name, part);
CREATE INDEX IF NOT EXISTS uploads_ip_time ON uploads (ip_hash, received_at);
CREATE INDEX IF NOT EXISTS uploads_time ON uploads (received_at);
