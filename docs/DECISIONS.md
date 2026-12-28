# Decisions
Format: context, decision, alternatives, trade-off, what would change it. Status of all: **Proposed**. Decider: the investor.
Licences and versions were checked on PyPI on 2026-12-22 unless noted.

## D-01 Local model through Ollama, not a paid API
**Context.** You want zero cost, and decks are confidential. **Decision.** Ollama (MIT) on the same computer, cloud disabled.
Model by hardware: Qwen3.5 9B at 16 GB, Qwen3.8 27B at 24 GB GPU memory, both reported as Apache 2.0.
| Option | Cost | Privacy | Quality |
|---|---|---|---|
| **Local open-weight model** | Hardware and electricity | Data stays local | Below the best hosted models |
| Free tier of a hosted API | Zero until limits | Data leaves; terms may allow training | Better |
| Paid API with contract | Per use | Contractual | Best |

**Trade-off.** We accept weaker prose and slower runs. The design compensates: short typed tasks, excerpt checks, no model arithmetic.
**Change if** the M3 extraction gate fails on the best model your hardware can run.

## D-02 Plain Python pipelines, not an agent framework
**Context.** The steps are known in advance and must be auditable. **Decision.** Ordinary functions recorded in a `runs` table.
**Alternatives.** LangGraph 1.3 (MIT) gives checkpoints and human pauses. CrewAI-style multi-agent setups give role-play.
**Trade-off.** We write about a hundred lines for resume and approval, and in return can read and test every step. A free-roaming agent
with a small local model is also the least reliable and hardest to secure option.
**Change if** diligence needs branching we cannot express clearly. Then use LangGraph for that module only.

## D-03 PydanticAI slim for model calls
**Decision.** `pydantic-ai-slim` (MIT) pointed at Ollama's local OpenAI-compatible endpoint, for typed output and validation retries.
**Alternatives.** Raw HTTP to Ollama (fewer dependencies, more code); LangChain (wider, heavier); LiteLLM (useful only with many providers).
**Change if** it causes upgrade pain: it sits behind one function, `llm.extract`, so replacing it touches one file.

## D-04 SQLite, not PostgreSQL or a cloud database
**Decision.** One SQLite file in WAL mode. **Why.** One user, no server, one-file backup, and constraints and triggers that enforce your rules.
**Alternatives.** PostgreSQL with pgvector (right for a team, needs running a server); DuckDB (excellent for analytics, not for many small writes).
**Trade-off.** One writer at a time. **Change if** several people use it at once.

## D-05 Rules enforced in the database, not only in prompts
**Context.** `CLAUDE.md` is guidance, not enforcement: Claude Code's own documentation says so and recommends hooks for blocking.
**Decision.** Three layers: database constraints, code checks, then prompts. Anything enforced by prompt alone counts as an open risk.
**Trade-off.** More work at the start, and occasionally the database will refuse something you want. That refusal is the feature.
**Limit.** Code with write access could insert a false approval. The CLI's typed confirmation and the audit log make that visible, not impossible.

## D-06 Docling for documents
**Decision.** Docling (MIT) for PDF, PowerPoint, Word and Excel with tables and OCR; `pypdf` (BSD) as a fast text fallback.
**Alternatives.** PyMuPDF is faster but AGPL or commercial. Marker and similar tools: check code and model licences separately.
**Trade-off.** Large install through PyTorch, slow without a GPU. **Found while testing:** the default Linux install adds proprietary NVIDIA
packages, so `pyproject.toml` uses the CPU build; and Docling needs `typer` below 0.28.

## D-07 Search: exact, then keywords, then vectors
**Decision.** SQL filters, SQLite FTS5, then `sqlite-vec` with `fastembed`. Vectors are added in M7, only if keyword search misses things.
**Alternatives.** Chroma, Qdrant, LanceDB: good, but a second store to back up and keep consistent.
**Trade-off.** Slower beyond roughly a million vectors, far above expected volume.

## D-08 SearXNG on your computer behind a query gate
**Decision.** Self-hosted SearXNG (AGPL-3.0) with JSON enabled, bound to localhost. `trafilatura` (Apache-2.0) extracts page text.
**Alternatives.** Paid search APIs (steadier, cost money); calling search sites directly (fragile).
**Trade-off.** Search engines may throttle or block it, and their terms apply to you. Expect gaps, so "search failed" is reported
separately from "nothing found". AGPL obligations concern distributing or offering a modified version as a service. We run it unmodified.

## D-09 Gmail: two separate permissions, no send code
**Context.** Google offers no draft-only permission: `gmail.compose` covers drafts and sending. **Decision.** Ingest uses only `gmail.readonly`.
Drafting uses a separate token in `outbound/`, whose code only calls `drafts.create`. A test and the guard hook fail on any send call.
**Safer default until M11:** export replies as `.eml` files you open and send yourself, needing no write permission.
**Trade-off.** Two sign-ins. In Google's "Testing" status, sign-in expires after 7 days; an "Internal" Workspace app avoids that but may need Blume's admin.

## D-10 Excel through openpyxl, recalculated by LibreOffice, checked by Python
**Decision.** `openpyxl` (MIT) writes formulas, LibreOffice (MPL-2.0) recalculates, and an independent Python engine must agree.
**Alternatives.** XlsxWriter (writes only); `formulas` (EUPL, partial function support). **Trade-off.** The returns logic exists twice. That is
deliberate: two implementations rarely make the same mistake.

## D-11 PowerPoint through python-pptx with cell references
**Decision.** Text holds tokens such as `{{Returns!C12|0.0x}}`; the renderer fills them and writes a manifest of every number.
**Why.** Then "deck matches Excel" is a test, not a proofreading job. **Trade-off.** Editing numbers by hand in PowerPoint breaks the link, so re-run instead.

## D-12 Score range, not a single score
**Decision.** Missing evidence widens the range (1 to 5) instead of receiving a middling 3.
**Why.** A 3 for "unknown" hides exactly what a first meeting should find out. **Trade-off.** Thin decks land in TRACK more often.
**Change if** the backtest shows that single scores rank past deals better.

## D-13 Coding agent: Claude Code or OpenCode
**Context.** You asked for `CLAUDE.md` and for free tools only. These conflict: Claude Code is proprietary and needs a paid plan or API use.
| | Claude Code | OpenCode |
|---|---|---|
| Licence | Proprietary | MIT |
| Cost | Paid plan or API | Free with a local model |
| Reads `CLAUDE.md` | Yes | Yes, when there is no `AGENTS.md` |
| Reads `.claude/skills` | Yes | Yes |
| Runs `.claude` hooks and path rules | Yes | Do not assume so. Tests and git checks still apply |
| Build quality | Strong | Depends on the local model |

**Recommendation.** If you already have a plan that includes Claude Code, use it to build. The finished product does not depend on it and costs nothing to run.
Otherwise use OpenCode. Either way, the coding agent sees synthetic data only.

## D-14 Podman, not Docker Desktop
**Decision.** Podman (Apache-2.0). **Why.** Docker Desktop is free commercially only below 250 employees and below $10M revenue.
**Trade-off.** Compose files need a compose provider installed.

## D-15 Streamlit dashboard, local only
**Decision.** Streamlit (Apache-2.0) on localhost, telemetry off, read-only except for the approval page.
**Alternatives.** A React app (nicer, much more code); static HTML (no approvals). **Change if** the team needs shared access.

---
# Added while building version 0.1
The target laptop has 7.4 GB of memory, no graphics card, no Ollama, no Microsoft Office and no LibreOffice.

## D-16 Rules first, model optional (changes D-01, D-03)
**Decision.** A rule-based reader and a written scoring rubric do the work. A local model, if installed, may only add figures the rules missed.
**Why.** It runs on this laptop, gives the same answer every time and cannot invent. **Trade-off.** It understands less free text: it finds stated figures, not subtle
arguments, and unusual wording is missed. **Change if** measured accuracy on real decks is too low. The gateway is ready for that.

## D-17 Light parsers instead of Docling for now (changes D-06)
**Decision.** `pypdf`, `python-pptx`, `openpyxl`. **Why.** Docling needs PyTorch. **Trade-off.** No OCR, so scanned decks are refused with a clear message.

## D-18 FastAPI and plain pages instead of Streamlit (changes D-15)
**Decision.** FastAPI (MIT) and Jinja2 (BSD), no JavaScript framework. **Why.** Lighter, full control of the look for presenting, and a strict page policy.
**Trade-off.** More template code than Streamlit.

## D-19 XlsxWriter plus our own formula checker (changes D-10)
**Decision.** XlsxWriter (BSD) writes formulas with their results stored. `memo/formula.py` evaluates each formula, and the outputs must equal the separate Python model.
**Why.** Without Office or LibreOffice, a file with no stored results would look empty. **Checked** against LibreOffice during the build: 3,325 formulas, no mismatch.
**Trade-off.** Only the functions we use are supported; anything else stops the build.

## D-20 Slides also saved as HTML
**Decision.** The same drawing calls produce PowerPoint and browser slides. **Why.** You can present without PowerPoint. **Trade-off.** Small differences in line breaks.

## D-21 Saved emails before live Gmail (order change)
**Decision.** Version 0.1 reads `.eml` files from a folder. **Why.** The full journey can be shown now, with no Google set-up or mailbox access.

## D-22 pip and a virtual environment instead of uv
**Why.** Python 3.13 was already installed and uv was not. `constraints.txt` pins the tested versions.

## D-23 Mailbox import with a choosing step (extends D-21)
**Decision.** The app takes a Google Takeout `.zip` or `.mbox`, sorts every email by rules, and reads only the ones the investor ticks. The uploaded mailbox is then deleted.
**Why.** A mailbox holds private mail that has nothing to do with deals, and sorting rules make mistakes. **Trade-off.** One extra click, and disk space for a second copy
while it works. **Change if** live read-only Gmail (M5) replaces it.

## D-24 Two workspaces, switched inside the app
**Decision.** `start.bat` opens the investor's own data in `~/vc-data`; the demo stays in `demo-data`. **Why.** The demo is wiped on every start, which would delete real work.

---
# Added in version 0.3, after five real decks

## D-25 A reader that knows where words sit, with OCR (reverses D-17)
**Decision.** `pypdfium2` (Apache-2.0 or BSD) gives each word with its position; `ingest/figures.py` pairs numbers with labels, table headings and chart axes. Slides that are only
pictures go through `rapidocr` (Apache-2.0) on `onnxruntime` (MIT). **Why.** The plain-text reader misnamed companies and could not open one deck of 36 pictures.
**Alternatives.** Docling (better tables, needs PyTorch, too heavy here); Tesseract (separate Windows install); a paid vision API (not free, sends decks out).
**Trade-off.** About 351 MB more on disk (measured on Linux), and picture slides take seconds each. **Risk.** Rules were tuned on five decks; other layouts will show misses.

## D-26 Fact check: the app does the sums, an agent finds the sources
**Decision.** `config/benchmarks.yaml` holds public figures with links. The app compares and works out the margin. New sources come from the investor or the `/fact-check` agent,
which receives a public question without the company's name. **Why.** A model that both searches and judges can invent a figure; here each source has a link and the arithmetic is code.
**Result bands** (how far outside the range of the sources): 3% in line, 15% close, 50% differs, above that far off. They are judgement. If the deck names its source, that source is the yardstick.
**Trade-off.** Research firms define markets differently, so a gap is a question for the founder, not proof of an error. The agent needs the investor's Claude plan; the rest is free.

## D-27 One library for all decks
**Decision.** Cards, table and board over one query (`library.py`), slide pictures made on demand, corrections kept as new rows. **Why.** The evidence log stays append-only (rule 2).

## D-28 Reading runs in the background
**Decision.** One worker thread and a progress page. **Why.** A picture deck can take minutes. **Trade-off.** Closing the window stops the reading; add the file again.

---
# Added in version 0.4: one report for beginners and experts

## D-29 Everything is built after upload
**Decision.** Reading a deck also runs the checks, the model and the memo. Opening a deal rebuilds them if a fact, an input or a fund rule changed. **Why.** Buttons such as
"Build the memo" hid the best part. **Trade-off.** A few more seconds per deck, and a new memo version after each change (old versions are kept).

## D-30 A model for every deck, a verdict only for complete ones
**Decision.** If the round, price or revenue is missing, a stand-in marked "not from the deck" is used, and the recommendation becomes NOT ENOUGH FACTS. If only the price is missing,
the model solves for the highest price that meets the hurdle, and the recommendation becomes PRICE NEEDED. **Why.** Refusing to build hid the analysis; quietly guessing would mislead.
**Alternative.** Industry averages, rejected until there is a sourced table. **Risk.** Someone reads an example as a result, so every page and slide with one says so.

## D-31 The question box searches, it does not write
**Decision.** Rules map everyday words to facts, ratios and model results, then search the slide text. **Why.** It runs on this laptop, answers at once and cannot invent.
**Trade-off.** It finds, it does not reason: "compare them with X" will not work. **Change if** a local model fits the laptop.

## D-32 Every figure on every slide is kept
**Decision.** The `slides` table holds each slide's words and every number with its nearest label, even when it fits no known topic. **Why.** Decks differ, and a missed topic should
not mean a lost number. **Trade-off.** Labels are chosen by position and can be wrong, so the slide picture sits beside them.

## D-33 Operating costs start from the profit in the deck
**Decision.** Costs are worked back from the EBITDA margin, else EBITDA, else burn. With none, a yearly loss of 10% of sales is assumed and labelled.
**Why.** The earlier rule assumed heavy burn and showed a profitable company losing money. Returns do not change, because the exit is priced on sales; profit and cash charts do.

---
# Added in version 0.5: search, a memo from each deck, own model and hosting

## D-34 Search opens the exact spot
**Decision.** Each slide is cut into small blocks with their place on the slide (`chunks`), indexed with SQLite's FTS5. Investor words are widened ("turnover" finds revenue), typing
mistakes are corrected from words that occur, and "revenue over 10 crore" filters all deals. **Why.** No extra service, answers in milliseconds on seven decks, and nothing leaves the computer.
**Alternatives.** Embeddings (find meaning, but need a model and memory, and miss exact numbers); Elasticsearch or Meilisearch (one more server). **Trade-off.** It matches words, not meaning.
**Change if** the investor often searches for ideas with no shared words. `config/models.yaml` already names a small open embedding model.

## D-35 The memo's shape comes from the deck
**Decision.** `memo/storyline.py` picks sections, order, headlines and pictures from what each deck holds. A section with nothing behind it is left out, so memos run 7 to 15 slides.
**Why.** One fixed set of 15 slides looked the same for every company. **Trade-off.** Two memos cannot be compared slide by slide; the Compare page does that.

## D-36 Your own model may sit on another machine (changes D-01)
**Decision.** The model address may be this computer, a private network, or your own server over HTTPS. Known commercial services and cloud tags are refused. A model may only find
quotes and improve wording. New numbers are refused. **Why.** The laptop is small and the investor plans a server. **Risk.** The app cannot prove that an HTTPS address belongs to you;
the refusal list covers common services only.

## D-37 One server for everything, a static page on Vercel
**Decision.** App, data and model run together on one server behind Caddy; only Caddy is reachable. One password (scrypt), lockout after six tries, allowed host names. The app refuses to host without both.
**Why.** The app needs a lasting disk and long jobs, which Vercel's functions do not give. **Alternatives.** Postgres and object storage with a rewrite for Vercel: more parts, more accounts, and decks spread over
more companies. **Change if** several people need separate accounts, or one server is too slow.

## D-38 Keep little on disk
**Decision.** Three memo versions per deal keep their files, slide words are stored once, pictures are remade when needed. Originals are never cleared.
