-- VC agent core schema (SQLite). The rules in CLAUDE.md that matter most are enforced HERE,
-- because a constraint cannot be talked out of its job the way a prompt can.
-- Every connection must run: PRAGMA foreign_keys = ON;

CREATE TABLE companies (
  id            INTEGER PRIMARY KEY,
  legal_name    TEXT,
  brand_name    TEXT NOT NULL,
  website       TEXT,
  sector        TEXT,
  geography     TEXT,
  is_stealth    INTEGER NOT NULL DEFAULT 0 CHECK (is_stealth IN (0,1)),
  is_portfolio  INTEGER NOT NULL DEFAULT 0 CHECK (is_portfolio IN (0,1)),
  stage         TEXT NOT NULL DEFAULT 'NEW' CHECK (stage IN
                ('NEW','SCREENED','PASSED','TRACKING','MEETING','DILIGENCE','IC','INVESTED','EXITED')),
  created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE UNIQUE INDEX ux_companies_website ON companies(lower(website)) WHERE website IS NOT NULL;

-- Where information came from. company_id NULL means public or market-wide.
CREATE TABLE sources (
  id            INTEGER PRIMARY KEY,
  company_id    INTEGER REFERENCES companies(id),
  kind          TEXT NOT NULL CHECK (kind IN
                ('deck','founder_email','founder_update','data_room','founder_call',
                 'registry','web','reference_call','customer_call','third_party_report','analyst')),
  independent   INTEGER NOT NULL CHECK (independent IN (0,1)),
  title         TEXT NOT NULL,
  locator       TEXT NOT NULL,           -- file path or URL
  sha256        TEXT,
  source_date   TEXT,                    -- date the information refers to
  retrieved_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  -- Anything the founder supplied can never count as independent.
  CHECK (NOT (independent = 1 AND kind IN
         ('deck','founder_email','founder_update','data_room','founder_call','analyst')))
);

-- Every material statement is a row. Decks, memos and screens render rows; they do not invent text.
CREATE TABLE claims (
  id            INTEGER PRIMARY KEY,
  company_id    INTEGER REFERENCES companies(id),
  topic         TEXT NOT NULL,
  statement     TEXT NOT NULL,
  metric        TEXT CHECK (metric IS NULL OR metric IN
                ('gmv','bookings','revenue','net_revenue','arr','mrr','gross_margin','contribution_margin',
                 'burn','cash','headcount','cac','ltv','churn','nrr','valuation_pre','valuation_post',
                 'round_size','market_size','other')),
  value         REAL,
  unit          TEXT CHECK (unit IS NULL OR unit IN ('INR_CR','USD_M','PCT','COUNT','MONTHS','RATIO')),
  period        TEXT,                    -- e.g. FY2026, 2026-11, 2026Q3
  fx_rate       REAL,
  fx_date       TEXT,
  status        TEXT NOT NULL DEFAULT 'UNKNOWN'
                CHECK (status IN ('VERIFIED','FOUNDER_CLAIM','ESTIMATE','UNKNOWN')),
  method        TEXT,                    -- required for ESTIMATE
  how_to_obtain TEXT,                    -- required for UNKNOWN
  confidence    TEXT CHECK (confidence IS NULL OR confidence IN ('LOW','MEDIUM','HIGH')),
  created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  CHECK (value IS NULL OR (metric IS NOT NULL AND unit IS NOT NULL AND period IS NOT NULL)),
  CHECK (status <> 'ESTIMATE' OR length(trim(coalesce(method,''))) > 0),
  CHECK (status <> 'UNKNOWN'  OR (value IS NULL AND length(trim(coalesce(how_to_obtain,''))) > 0))
);

CREATE TABLE evidence (
  id         INTEGER PRIMARY KEY,
  claim_id   INTEGER NOT NULL REFERENCES claims(id),
  source_id  INTEGER NOT NULL REFERENCES sources(id),
  relation   TEXT NOT NULL CHECK (relation IN ('SUPPORTS','CONTRADICTS','CONTEXT')),
  excerpt    TEXT NOT NULL,
  location   TEXT,                       -- page, slide, cell
  UNIQUE (claim_id, source_id, relation, location)
);

-- Rule: VERIFIED needs an independent supporting source.
CREATE TRIGGER claims_no_insert_verified BEFORE INSERT ON claims WHEN NEW.status = 'VERIFIED'
BEGIN SELECT RAISE(ABORT, 'insert the claim first, attach evidence, then promote to VERIFIED'); END;

CREATE TRIGGER claims_verified_needs_independent BEFORE UPDATE OF status ON claims
WHEN NEW.status = 'VERIFIED' AND NOT EXISTS (
  SELECT 1 FROM evidence e JOIN sources s ON s.id = e.source_id
  WHERE e.claim_id = NEW.id AND e.relation = 'SUPPORTS' AND s.independent = 1)
BEGIN SELECT RAISE(ABORT, 'VERIFIED requires an independent supporting source'); END;

-- Editing the substance of a verified claim is not allowed: write a new claim.
CREATE TRIGGER claims_verified_frozen BEFORE UPDATE OF statement, value, unit, period, metric ON claims
WHEN OLD.status = 'VERIFIED'
BEGIN SELECT RAISE(ABORT, 'verified claims are frozen; create a new claim'); END;

CREATE TRIGGER evidence_no_delete BEFORE DELETE ON evidence
BEGIN SELECT RAISE(ABORT, 'evidence is append-only'); END;
CREATE TRIGGER evidence_no_update BEFORE UPDATE ON evidence
BEGIN SELECT RAISE(ABORT, 'evidence is append-only'); END;
CREATE TRIGGER sources_no_update BEFORE UPDATE ON sources
BEGIN SELECT RAISE(ABORT, 'sources are immutable; add a new source'); END;

-- Rule: one company's private information never supports another company's claim.
CREATE TRIGGER evidence_company_isolation BEFORE INSERT ON evidence
WHEN (SELECT company_id FROM sources WHERE id = NEW.source_id) IS NOT NULL
 AND (SELECT company_id FROM sources WHERE id = NEW.source_id)
     IS NOT (SELECT company_id FROM claims WHERE id = NEW.claim_id)
BEGIN SELECT RAISE(ABORT, 'cross-company evidence is forbidden'); END;

-- Rule: a human approves every consequential action. Each approval is single use.
CREATE TABLE approvals (
  id           INTEGER PRIMARY KEY,
  company_id   INTEGER REFERENCES companies(id),
  action       TEXT NOT NULL CHECK (action IN ('STAGE_CHANGE','CREATE_DRAFT','WEB_QUERY','FAIR_VALUE_CHANGE')),
  payload      TEXT NOT NULL,            -- exact thing approved, e.g. 'PASSED'
  status       TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','APPROVED','REJECTED','USED')),
  decided_by   TEXT,
  decided_at   TEXT,
  CHECK (status = 'PENDING' OR (decided_by IS NOT NULL AND decided_at IS NOT NULL))
);

CREATE TRIGGER stage_needs_approval BEFORE UPDATE OF stage ON companies
WHEN NEW.stage <> OLD.stage AND NOT (OLD.stage = 'NEW' AND NEW.stage = 'SCREENED')
 AND NOT EXISTS (SELECT 1 FROM approvals a WHERE a.company_id = NEW.id AND a.action = 'STAGE_CHANGE'
                 AND a.payload = NEW.stage AND a.status = 'APPROVED')
BEGIN SELECT RAISE(ABORT, 'stage change requires an approved approval'); END;

CREATE TRIGGER stage_consumes_approval AFTER UPDATE OF stage ON companies WHEN NEW.stage <> OLD.stage
BEGIN
  UPDATE approvals SET status = 'USED' WHERE id = (
    SELECT id FROM approvals WHERE company_id = NEW.id AND action = 'STAGE_CHANGE'
      AND payload = NEW.stage AND status = 'APPROVED' ORDER BY id LIMIT 1);
  INSERT INTO audit_log(actor, action, detail)
  VALUES ('db', 'stage_change', NEW.id || ':' || OLD.stage || '->' || NEW.stage);
END;

CREATE TABLE screens (
  id             INTEGER PRIMARY KEY,
  company_id     INTEGER NOT NULL REFERENCES companies(id),
  scores_json    TEXT NOT NULL CHECK (json_valid(scores_json)),
  score_low      REAL NOT NULL CHECK (score_low BETWEEN 1 AND 5),
  score_high     REAL NOT NULL CHECK (score_high BETWEEN 1 AND 5),
  recommendation TEXT NOT NULL CHECK (recommendation IN ('PASS','TRACK','TAKE_MEETING')),
  reasons_json   TEXT NOT NULL CHECK (json_array_length(reasons_json) = 3),
  change_my_mind TEXT NOT NULL,
  config_hash    TEXT NOT NULL,
  model_id       TEXT NOT NULL,
  prompt_hash    TEXT NOT NULL,
  created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  CHECK (score_low <= score_high)
);

CREATE TABLE beliefs (
  id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
  statement TEXT NOT NULL, disproof_test TEXT NOT NULL,
  verdict TEXT NOT NULL DEFAULT 'OPEN' CHECK (verdict IN ('OPEN','HOLDING','BROKEN')),
  set_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE red_flags (
  id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
  claim_id INTEGER REFERENCES claims(id), description TEXT NOT NULL,
  severity INTEGER NOT NULL CHECK (severity BETWEEN 1 AND 5),
  likelihood INTEGER NOT NULL CHECK (likelihood BETWEEN 1 AND 5),
  mitigation TEXT NOT NULL, deal_breaker INTEGER NOT NULL CHECK (deal_breaker IN (0,1)),
  needs_expert TEXT CHECK (needs_expert IS NULL OR needs_expert IN ('LAWYER','ACCOUNTANT','TECHNICAL'))
);

CREATE TABLE portfolio_metrics (
  id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
  metric TEXT NOT NULL, value REAL NOT NULL, unit TEXT NOT NULL,
  as_of TEXT NOT NULL,                   -- period END date the number describes, YYYY-MM-DD
  plan_value REAL, source_id INTEGER NOT NULL REFERENCES sources(id),
  UNIQUE (company_id, metric, as_of, source_id)
);
-- Latest value always travels with its age. Nothing reads portfolio_metrics directly for display.
CREATE VIEW v_latest_metrics AS
SELECT m.*, CAST(julianday('now') - julianday(m.as_of) AS INTEGER) AS age_days,
       (julianday('now') - julianday(m.as_of)) > 45 AS is_stale
FROM portfolio_metrics m
WHERE m.id = (SELECT id FROM portfolio_metrics x WHERE x.company_id = m.company_id AND x.metric = m.metric
              ORDER BY x.as_of DESC, x.id DESC LIMIT 1);

CREATE TABLE outbound_queries (
  id INTEGER PRIMARY KEY, company_id INTEGER REFERENCES companies(id), query TEXT NOT NULL,
  decision TEXT NOT NULL CHECK (decision IN ('ALLOWED','BLOCKED')), reason TEXT NOT NULL,
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE runs (
  id INTEGER PRIMARY KEY, pipeline TEXT NOT NULL, step TEXT NOT NULL, input_hash TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('RUNNING','DONE','FAILED')),
  model_id TEXT, prompt_hash TEXT, error TEXT,
  started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), ended_at TEXT
);
-- Finished work is never repeated for identical input: this is what makes reruns safe.
CREATE UNIQUE INDEX ux_runs_done ON runs(pipeline, step, input_hash) WHERE status = 'DONE';

CREATE TABLE audit_log (
  id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL,
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
