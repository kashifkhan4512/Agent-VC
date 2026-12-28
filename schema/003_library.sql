-- Deal library: claims about the outside world, the sources they are checked against, corrections and notes.

ALTER TABLE companies ADD COLUMN starred INTEGER NOT NULL DEFAULT 0 CHECK (starred IN (0,1));
ALTER TABLE companies ADD COLUMN archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0,1));

CREATE TABLE market_claims (
  id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
  source_id INTEGER NOT NULL REFERENCES sources(id), subject TEXT NOT NULL, place TEXT NOT NULL,
  value REAL NOT NULL, unit TEXT NOT NULL CHECK (unit IN ('USD_M','INR_CR','COUNT','CAGR')), year INTEGER,
  excerpt TEXT NOT NULL, page INTEGER NOT NULL, shown TEXT NOT NULL,
  cagr_stated REAL, cagr_implied REAL, hidden INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX ix_market_claims ON market_claims(company_id);

-- Public figures only. A link is required, so every comparison can be opened and read.
CREATE TABLE benchmarks (
  id INTEGER PRIMARY KEY, market_claim_id INTEGER REFERENCES market_claims(id),
  subject TEXT NOT NULL, must TEXT NOT NULL DEFAULT '', must_not TEXT NOT NULL DEFAULT '', place TEXT NOT NULL,
  year INTEGER, value REAL NOT NULL, unit TEXT NOT NULL CHECK (unit IN ('USD_M','INR_CR','COUNT','CAGR')),
  publisher TEXT NOT NULL CHECK (length(trim(publisher)) > 0), url TEXT NOT NULL CHECK (url LIKE 'https://%' OR url LIKE 'http://%'),
  note TEXT NOT NULL DEFAULT '', checked_on TEXT NOT NULL, added_by TEXT NOT NULL
);

-- A figure the reader got wrong. The original row stays; it is only taken out of use.
CREATE TABLE claim_edits (
  claim_id INTEGER PRIMARY KEY REFERENCES claims(id), person TEXT NOT NULL CHECK (length(trim(person)) > 0),
  reason TEXT NOT NULL, at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TRIGGER verified_claims_stay BEFORE INSERT ON claim_edits
WHEN (SELECT status FROM claims WHERE id = NEW.claim_id) = 'VERIFIED'
BEGIN SELECT RAISE(ABORT, 'a verified claim cannot be taken out of use'); END;

CREATE TABLE notes (
  id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), body TEXT NOT NULL,
  person TEXT NOT NULL, at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
