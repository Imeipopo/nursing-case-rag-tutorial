DROP TABLE IF EXISTS docs;
DROP TABLE IF EXISTS chunks;
DROP TABLE IF EXISTS chunk_fts;

CREATE TABLE docs (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  journal TEXT,
  year INTEGER,
  url TEXT,
  type TEXT,
  extra TEXT
);

CREATE TABLE chunks (
  id INTEGER PRIMARY KEY,
  doc INTEGER NOT NULL,
  i INTEGER,
  section TEXT,
  text TEXT NOT NULL
);
CREATE INDEX chunks_doc ON chunks(doc);

-- 只存索引不存原文（content=''），原文在 chunks。rowid = chunks.id
CREATE VIRTUAL TABLE chunk_fts USING fts5(grams, content='');

CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  expires INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS login_fails (
  ip TEXT PRIMARY KEY,
  count INTEGER NOT NULL,
  first_at INTEGER NOT NULL
);
