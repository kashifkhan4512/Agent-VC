-- Every slide as text, with every figure on it, so nothing in a deck is lost even when it fits no known topic.
CREATE TABLE slides (
  id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id), page INTEGER NOT NULL,
  title TEXT NOT NULL DEFAULT '', body_json TEXT NOT NULL CHECK (json_valid(body_json)),
  figures_json TEXT NOT NULL CHECK (json_valid(figures_json)), UNIQUE (document_id, page)
);
