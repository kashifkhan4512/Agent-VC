-- Search. Each chunk is one block of a slide with its place on the slide, so a result can open at the exact spot.
-- The words live only here: the full-text index points at this table and keeps no copy.
ALTER TABLE slides ADD COLUMN ratio REAL NOT NULL DEFAULT 0.5625;

CREATE TABLE chunks (
  id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id), company_id INTEGER NOT NULL REFERENCES companies(id),
  page INTEGER NOT NULL, title TEXT NOT NULL DEFAULT '', body TEXT NOT NULL,
  x0 REAL, y0 REAL, x1 REAL, y1 REAL  -- shares of the slide's width and height; empty when the place is unknown
);
CREATE INDEX ix_chunks ON chunks(document_id, page);
CREATE INDEX ix_chunks_company ON chunks(company_id);
CREATE VIRTUAL TABLE chunk_index USING fts5(title, body, content='chunks', content_rowid='id', tokenize='porter unicode61 remove_diacritics 2', prefix='2 3');
CREATE VIRTUAL TABLE chunk_words USING fts5vocab('chunk_index', 'row');
CREATE TRIGGER chunks_in AFTER INSERT ON chunks BEGIN
  INSERT INTO chunk_index(rowid, title, body) VALUES (NEW.id, NEW.title, NEW.body);
END;
CREATE TRIGGER chunks_out AFTER DELETE ON chunks BEGIN
  INSERT INTO chunk_index(chunk_index, rowid, title, body) VALUES ('delete', OLD.id, OLD.title, OLD.body);
END;

-- Decks read before this version: move their words over, without a place until they are read again.
INSERT INTO chunks(document_id, company_id, page, title, body)
SELECT s.document_id, d.company_id, s.page, s.title, j.value
FROM slides s JOIN documents d ON d.id = s.document_id, json_each(s.body_json) j WHERE d.company_id IS NOT NULL;
UPDATE slides SET body_json = '[]';
