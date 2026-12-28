-- Tables the application needs on top of the rules in 001.

CREATE TABLE documents (
  id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources(id),
  company_id INTEGER REFERENCES companies(id), filename TEXT NOT NULL,
  sha256 TEXT NOT NULL UNIQUE, pages_json TEXT NOT NULL CHECK (json_valid(pages_json)),
  warnings_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(warnings_json))
);

-- Model inputs. Each has a bear, base and bull value, a status and a source.
CREATE TABLE deal_inputs (
  company_id INTEGER NOT NULL REFERENCES companies(id), key TEXT NOT NULL,
  bear REAL NOT NULL, base REAL NOT NULL, bull REAL NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('VERIFIED','FOUNDER_CLAIM','ESTIMATE','ASSUMPTION','PUBLIC','CONFIRMED')),
  source TEXT NOT NULL CHECK (length(trim(source)) > 0), source_date TEXT NOT NULL,
  PRIMARY KEY (company_id, key)
);

-- When sources disagree, both claims stay and the choice is written down.
CREATE TABLE conflicts (
  id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), topic TEXT NOT NULL,
  claim_a INTEGER NOT NULL REFERENCES claims(id), claim_b INTEGER NOT NULL REFERENCES claims(id),
  relied_on INTEGER NOT NULL REFERENCES claims(id), reason TEXT NOT NULL,
  CHECK (relied_on IN (claim_a, claim_b)), UNIQUE (claim_a, claim_b)
);

CREATE TABLE drafts (
  id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
  recipient TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL,
  content_hash TEXT NOT NULL, approval_id INTEGER REFERENCES approvals(id), exported_path TEXT
);
CREATE TRIGGER draft_export_needs_approval BEFORE UPDATE OF exported_path ON drafts
WHEN NOT EXISTS (SELECT 1 FROM approvals a WHERE a.id = NEW.approval_id AND a.company_id = NEW.company_id
                 AND a.action = 'CREATE_DRAFT' AND a.payload = NEW.content_hash AND a.status = 'APPROVED')
BEGIN SELECT RAISE(ABORT, 'draft export requires an approval of this exact text'); END;
CREATE TRIGGER draft_export_consumes_approval AFTER UPDATE OF exported_path ON drafts
BEGIN UPDATE approvals SET status = 'USED' WHERE id = NEW.approval_id; END;

CREATE TABLE holdings (
  company_id INTEGER PRIMARY KEY REFERENCES companies(id), invested_on TEXT NOT NULL,
  cost_usd_m REAL NOT NULL CHECK (cost_usd_m > 0), ownership_pct REAL NOT NULL,
  last_post_usd_m REAL NOT NULL, last_round TEXT NOT NULL, last_round_date TEXT NOT NULL,
  fair_value_usd_m REAL NOT NULL, fair_value_basis TEXT NOT NULL, reserves_usd_m REAL NOT NULL
);
CREATE TRIGGER fair_value_needs_approval BEFORE UPDATE OF fair_value_usd_m ON holdings
WHEN NEW.fair_value_usd_m <> OLD.fair_value_usd_m AND NOT EXISTS (
  SELECT 1 FROM approvals a WHERE a.company_id = NEW.company_id AND a.action = 'FAIR_VALUE_CHANGE'
  AND CAST(a.payload AS REAL) = NEW.fair_value_usd_m AND a.status = 'APPROVED')
BEGIN SELECT RAISE(ABORT, 'fair value change requires an approval'); END;
CREATE TRIGGER fair_value_consumes AFTER UPDATE OF fair_value_usd_m ON holdings
WHEN NEW.fair_value_usd_m <> OLD.fair_value_usd_m
BEGIN UPDATE approvals SET status = 'USED' WHERE id = (SELECT id FROM approvals WHERE company_id = NEW.company_id
  AND action = 'FAIR_VALUE_CHANGE' AND CAST(payload AS REAL) = NEW.fair_value_usd_m AND status = 'APPROVED' LIMIT 1); END;

CREATE TABLE portfolio_events (
  id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
  kind TEXT NOT NULL CHECK (kind IN ('UPDATE_RECEIVED','LEADER_LEFT','NOTE')), detail TEXT NOT NULL,
  on_date TEXT NOT NULL, source_id INTEGER REFERENCES sources(id)
);
CREATE TABLE belief_topics (
  belief_id INTEGER NOT NULL REFERENCES beliefs(id), topic TEXT NOT NULL, PRIMARY KEY (belief_id, topic)
);
CREATE INDEX ix_claims_company ON claims(company_id, topic);

CREATE TABLE inbox_items (
  id INTEGER PRIMARY KEY, message_key TEXT NOT NULL UNIQUE, sender TEXT NOT NULL, subject TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('PITCH','WARM_INTRO','FOUNDER_UPDATE','OTHER','NEEDS_YOU')),
  reason TEXT NOT NULL, company_id INTEGER REFERENCES companies(id), referrer TEXT, received TEXT
);
CREATE TABLE memos (
  id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), created_at TEXT NOT NULL,
  decision_json TEXT NOT NULL CHECK (json_valid(decision_json)), xlsx_path TEXT NOT NULL, pptx_path TEXT NOT NULL,
  evidence_mark TEXT NOT NULL, model_checks INTEGER NOT NULL, traced INTEGER NOT NULL
);
