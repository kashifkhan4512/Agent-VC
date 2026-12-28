# Architecture
**Status:** proposed, awaiting approval. Reasons and alternatives for each choice are in `DECISIONS.md`.

## 1. In one paragraph
A single-user Python application on your own computer. Files and emails come in, a local model turns them into typed
claims with excerpts, ordinary code checks and calculates, and a database refuses anything that breaks the rules. You
approve every action that leaves the machine. The model reads and writes prose. It never calculates, sends or decides.

## 2. Requirements that shaped it
| Requirement | Consequence |
|---|---|
| Free and open source | Local model through Ollama, SQLite, LibreOffice, self-hosted search |
| Deal data confidential | Local-first; internet use limited to two small modules |
| Never invent, always tag | Claims ledger with database constraints, not just prompts |
| Deck must match Excel | Slides hold cell references, not numbers |
| You decide | Approval records, single use, checked by the database |
| One investor, perhaps hundreds of decks a year | No servers, queues or microservices. Minutes per deck is acceptable |

Assumed volume (to confirm): up to 50 inbound emails a day, 20 screens a week, 2-3 active diligences, up to 100 portfolio updates a month.

## 3. System
```mermaid
flowchart LR
  subgraph IN[Inputs]
    G[Gmail read-only]
    U[Uploaded decks and files]
    L[LinkedIn files you export]
  end
  subgraph A[Zone A: quarantine. Untrusted text, no tools]
    P[Parse and OCR] --> X[Model extracts typed fields] --> V[Code checks excerpts]
  end
  subgraph CORE[Core: no model, no internet]
    DB[(SQLite: claims, evidence, approvals, audit)]
    F[Finance engine]
  end
  subgraph B[Zone B: internet, no private data]
    Q[Query gate] --> S[SearXNG] --> W[Fetch page text]
  end
  subgraph C[Zone C: private data, no internet]
    SC[Screen] --- DD[Diligence] --- CH[Challenge]
  end
  subgraph M[Outputs]
    XL[Excel] --> D[PowerPoint]
    DA[Dashboard]
  end
  H{You approve}
  subgraph Z[Zone D: no model]
    DR[Gmail draft or .eml]
  end
  G --> P
  U --> P
  L --> P
  V --> DB
  W -->|new untrusted text| P
  DB <--> C
  C -->|public question only| Q
  DB --> F --> XL
  DB --> DA
  DB --> H --> DR
```

## 4. Why zones
An agent that reads untrusted content, holds private data and can communicate externally can be tricked into leaking.
Security guidance says to allow at most two of the three. Each zone is missing at least one:

| Zone | Untrusted text | Private data | Can act externally | What enforces it |
|---|---|---|---|---|
| A ingest | yes | one document | **no** | No tools, JSON output only, import rules |
| B research | yes | **no** | yes, read only | Query gate, import rules |
| C analysis | **indirect** (typed claims and excerpts) | yes, one company | **no** | No network imports, company filter |
| D outbound | **no** | approved text only | yes, drafts | No model, approval check |

Limit: this is one program on one computer, so zones are code boundaries checked by `import-linter`, not separate
machines. That stops mistakes and most injection paths. It does not stop malware on your computer.

## 5. A deck's journey
```mermaid
sequenceDiagram
  participant You
  participant Code
  participant Model as Local model
  participant DB as Database
  You->>Code: vc screen deck.pdf
  Code->>Code: hash, parse, OCR
  Code->>Model: page text + schema (no tools)
  Model-->>Code: fields + excerpts
  Code->>Code: excerpt really in page? units? arithmetic?
  Code->>DB: claims as FOUNDER_CLAIM or UNKNOWN
  Code->>DB: check exclusions, conflicts, duplicates
  Code->>Model: score against anchors, cite claim IDs
  Code->>Code: compute score range, apply thresholds
  Code-->>You: one-page screen
  You->>DB: approve TRACKING
  DB-->>Code: approval used once, stage changed, audit row
```

## 6. Data model
```mermaid
erDiagram
  COMPANIES ||--o{ SOURCES : has
  COMPANIES ||--o{ CLAIMS : about
  CLAIMS ||--o{ EVIDENCE : backed_by
  SOURCES ||--o{ EVIDENCE : provides
  COMPANIES ||--o{ SCREENS : scored_in
  COMPANIES ||--o{ BELIEFS : depends_on
  COMPANIES ||--o{ RED_FLAGS : carries
  COMPANIES ||--o{ PORTFOLIO_METRICS : reports
  COMPANIES ||--o{ APPROVALS : needs
```
The full SQL is `schema/001_init.sql`. These rules are already enforced there and tested:

| Your rule | Database behaviour |
|---|---|
| Deck is a claim, not evidence | Founder material cannot be flagged independent |
| VERIFIED needs an independent source | Promotion is refused without one |
| ESTIMATE shows its method; UNKNOWN says how to find out | Row refused if missing |
| Numbers carry unit and period | Row refused if missing |
| Keep companies apart | Company B's file cannot support company A's claim |
| No status change without approval | Update refused; each approval works once |
| Never carry an old number forward | Latest value is always returned with its age |
| Keep history | Evidence, sources and the audit log cannot be edited or deleted |

The only automatic stage change is NEW to SCREENED, which records that processing finished. It is not a decision.

## 7. Memory: two systems, kept separate
| | Coding memory (helps build it) | Deal memory (helps use it) |
|---|---|---|
| Stored in | Markdown in this repo | SQLite in `~/vc-data/`, outside the repo |
| Always loaded | `CLAUDE.md` (under 200 lines), `memory/STATE.md`, `memory/LESSONS.md` | Nothing |
| Loaded when needed | `.claude/rules/` by path, skills by task, docs by link | Claims for one company, by query |
| Search | File names and headings | Exact filters, full-text (FTS5), then vectors |
| Forgetting | STATE is overwritten; LESSONS capped at 40 lines | Never deleted; marked stale by age |
| Must never hold | Anything about a real deal | Code instructions |

Why this order: the more specific and concise the instructions, the better a model follows them, so only rules needed every
session are always loaded. A lesson that can become a test or constraint should, because a test never forgets.

Vector search is last on purpose. "FY2026 revenue for company 12" is an exact lookup. Similarity search returns a
plausible neighbour, which in finance means the wrong year or the wrong company.

## 8. Failure handling
| Failure | Behaviour |
|---|---|
| Model returns invalid JSON | Two retries with the error, then the step is FAILED and visible |
| Excerpt not found in the source | Value dropped and logged as a suspected fabrication |
| Crash halfway | Rerun continues; finished steps are keyed by input hash and skipped |
| Gmail token expired | Clear message. Never reported as "no new mail" |
| Search engine blocks or fails | "Not found, search unavailable", never "no competitors found" |
| Excel check fails | Deck is not built |
| Disk lost | Nightly encrypted backup, restore tested in M12 |

## 9. When to revisit
- **Two or more users at once:** move SQLite to PostgreSQL and add logins.
- **Extraction accuracy below the M3 gate:** bigger local model first, then a hosted model with a contract, which ends "free".
- **Over about 1 million claims:** revisit search and archiving.
