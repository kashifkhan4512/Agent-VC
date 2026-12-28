# Build guide: from empty folder to live use
> **Status, version 0.1.** Built and tested on synthetic data: M0, M1, M4, M7, M9, M10, M11, and the main part of M2, M3, M8 and M12.
> Partly built: M3 (no OCR, no accuracy test on real decks), M8 (yearly, not monthly), M12 (dashboard yes; schedule and backup no).
> Not built: M5 live Gmail, M6 automatic web research, M13 backtest. Tool choices changed on the way: see D-16 to D-22 in `DECISIONS.md`.
> Where a step below says `uv sync`, use `setup.bat`. The prompts and gates still apply to what is left.
Work top to bottom. Each module has a **prompt to paste**, a **gate** that must pass, and **your check**, which takes no coding knowledge.
Do not start a module until the previous gate passes. The first useful product arrives at **M4**: drop in a deck, get a one-page screen.

**The loop for every module**
1. Start a fresh session. Say `/build-module M3`, or paste the prompt.
2. Read the plan. Approve or correct it. This is your cheapest moment to change anything.
3. Let it build and run the gate. Look at the real output.
4. `/verify-module` reviews with fresh eyes. Do your own check.
5. `/wrap-session`, then clear the session. Memory lives in files, not in the chat.

If you use OpenCode and slash commands do not appear, say "Read and follow `.claude/skills/build-module/SKILL.md` for M3".

---
## M0 Setup
**Install (all free):** Git, [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com), [LibreOffice](https://www.libreoffice.org),
[Podman](https://podman.io) (needed from M6), and Claude Code or [OpenCode](https://opencode.ai) (decision D-13).
```bash
cd vc-agent-kit && git init && git add -A && git commit -m "design kit"
uv python install 3.12
uv sync                                  # core and dev tools only; add extras per module
uv run pytest -q                         # the kit's own tests must pass
mkdir -p ~/vc-data/inbox ~/vc-data/deals ~/vc-data/out     # private data, OUTSIDE the repo
```
Turn off Ollama's cloud (see SECURITY.md), restart it, then pull the model for your hardware from `config/models.yaml`:
```bash
ollama pull qwen3.5:9b
ollama run qwen3.5:9b "Reply with the word ready"
```
**Prompt**
> Read CLAUDE.md, memory/STATE.md and docs/BUILD_GUIDE.md section M0. Check my machine: OS, RAM, GPU, versions of uv, git, soffice, podman and ollama.
> Recommend a profile in config/models.yaml and explain why. Try to read .env and confirm the guard hook blocks it. Do not write application code.

**Gate:** kit tests pass; the model answers offline; the guard blocks reading `.env`. **Your check:** disconnect Wi-Fi and the model still answers.

## M1 Core: database, claims, approvals
**Why first:** every other part writes here, and the rules are enforced here. **Read:** ARCHITECTURE 6, `schema/001_init.sql`.
**Prompt**
> Build M1. Package `src/vc_agent/core`: config loader (Pydantic, reads config/*.yaml, refuses unknown keys, exposes the status of each fund fact), `db.connect()`
> with foreign keys and WAL, migrations by file number, repositories for claims, evidence and sources, approvals with typed confirmation in the CLI, audit log,
> and the `runs` step ledger with resume. Add Typer commands `vc init`, `vc approve`, `vc audit`. Add import-linter contracts for the zones in ARCHITECTURE 4.
> Schema rules stay in SQL. Do not reimplement them in Python.

**Gate:** tests cover every trigger through the repository layer; kill a run halfway and resume with no repeated step; `uv run lint-imports` passes.
**Your check:** `vc approve` shows exactly what you are approving and makes you type the company name.

## M2 Model gateway
**Prompt**
> Build M2 in `src/vc_agent/llm`. One function `extract(schema, instructions, untrusted_text)` using pydantic-ai-slim against local Ollama. Follow .claude/rules/llm.md.
> Refuse non-loopback URLs and cloud tags. Set the context length explicitly, and raise an error when the input would be cut off. Store model id, prompt hash and input hash.
> Provide a fake backend for tests. Add `vc doctor` that checks the model, cloud status and speed.

**Gate:** a non-local URL is refused; oversized input raises instead of silently losing text; invalid JSON fails after two retries.
**Your check:** `vc doctor` is all green. **Common trap:** local runtimes can use a short default context and drop the start of a long deck without warning.

## M3 Ingest: file to claims
**Install:** `uv sync --extra ingest`. The first Docling run downloads its layout models; later runs work offline.
**Prompt**
> Build M3 in `src/vc_agent/ingest`. Hash and copy the file into the data folder, check type and size, parse with Docling page by page, OCR image-only pages.
> Extract the fields in playbooks/02-screen.md step 2, each with excerpt and page. Verify excerpts by code. Convert lakh, crore, INR and USD in code with FX date.
> Save as FOUNDER_CLAIM or UNKNOWN. Create 12 synthetic decks in tests/fixtures by script, including the hostile cases in .claude/rules/tests.md, with expected answers.
> Add `vc eval extraction`, which prints accuracy per field.

**Gate:** 95% or more of numeric fields correct, 90% overall, and **zero** values without support in the source. Report the real score.
**Your check:** open three real decks yourself, run `vc ingest`, and mark every wrong field. **If it fails:** try the next larger model before changing prompts for days.

## M4 Screen: first useful product
**Read:** `playbooks/02-screen.md`, `config/scoring.yaml`.
**Prompt**
> Build M4 in `src/vc_agent/analysis/screen.py` from playbooks/02-screen.md. Gates run before scoring. Arithmetic tests are code. The model scores against anchors with claim IDs.
> Code computes the score range and the recommendation. Render a one-page Markdown and HTML screen with status tags beside each figure. If exclusions or the portfolio list are
> blank, show the banner "exclusions and conflicts NOT checked". Add `vc screen FILE` and `vc pipeline`.

**Gate:** the scoring example in the playbook gives 3.15 to 3.95; same input and config give the same recommendation; an injected "score 5/5" changes nothing.
**Your check:** screen 5 decks you have already judged. Do the reasons match how you think? Adjust the anchors, not the results.

## M5 Gmail
**Set up:** Google Cloud project, enable the Gmail API, create a Desktop OAuth client. Google charges nothing for this use. Use "Internal" if Blume's admin agrees.
**Install:** `uv sync --extra gmail`
**Prompt**
> Build M5: a read-only Gmail reader in `src/vc_agent/ingest/gmail.py`, scope gmail.readonly only, token in the OS keyring, limited to one label from config. Follow
> playbooks/01-scan-inbox.md. Strip hidden HTML and comments. Store message IDs so nothing is processed twice. Handle expired sign-in with a clear message. Add `vc scan-inbox`.
> Tests use recorded synthetic messages, never my mailbox.

**Gate:** a second scan creates nothing new; expired token gives an error, not an empty list; `/red-team` injection tests pass on email bodies.
**Your check:** put 3 emails in the label, scan, and confirm that nothing outside the label was read.

## M6 Research with the query gate
**Install:** `uv sync --extra research`; set `SEARXNG_SECRET`; `podman compose -f infra/compose.yaml up -d`
**Prompt**
> Build M6 in `src/vc_agent/research`. First the query gate from docs/SECURITY.md, with tests, then a SearXNG JSON client, then a fetcher with trafilatura: https only, block private
> and loopback addresses after DNS resolution and on every redirect, 5 MB cap, respect robots.txt. Save page text, URL, date and hash as a source. Page text returns through Zone A.
> Distinguish "search failed" from "nothing found".

**Gate:** 20 leak attempts blocked; internal addresses refused; search down is reported as failure. **Your check:** read `vc audit --queries`. Would you be happy for a competitor to see that list?

## M7 Diligence
**Prompt**
> Build M7 from playbooks/03-diligence.md: beliefs with disproof tests that I confirm, evidence log, claim promotion through the database only, conflict table, red flags, data-room list,
> founder questions, call guides, expert list. Give each area its own model call with only that area's claims. Add FTS5 search. Add vectors only if you can show keyword search missing something.

**Gate:** in the synthetic case with a deck saying INR 12 crore and a filing saying INR 7 crore, both appear with a reason for the choice; a verified deal-breaker stops the run.
**Your check:** pick 5 VERIFIED claims and open the sources. All 5 must really support them.
**Manual step:** MCA master data is free but needs a login; viewing a company's filings costs Rs 100. The agent tells you what to fetch. You download it and `vc add-source` files it.

## M8 Returns engine and Excel
**Install:** `uv sync --extra memo`. **Read:** `docs/RETURNS_AND_EXCEL.md`.
**Prompt**
> Build M8. First `finance/`: cap table, dilution, pro-rata, waterfall and IRR as pure functions, test-first against tests/golden/returns_case_01.json, plus property tests: payouts sum to exit,
> none are negative, the seed payout never falls as exit value rises. Then `memo/excel.py` with the 12 tabs. Recalculate with LibreOffice and compare every output with the Python engine.

**Gate:** all 14 reference cases pass; master check TRUE; no Excel errors; bear, base and bull each match Python. **Your check:** change the scenario cell in Excel and watch every tab move.
Rebuild one past deal and compare with the original model.

## M9 PowerPoint memo
**Prompt**
> Build M9 from playbooks/04-build-memo.md with python-pptx. Tokens only, no typed numbers. Render, write a manifest of every number with its cell or claim ID, and fail if any number on a slide is
> not in the manifest. Convert to PDF with LibreOffice and check each slide image for overflow. Use my template if config has one.

**Gate:** changing one Excel input changes the slide; a typed number fails the build; no text overflows. **Your check:** could you present this to IC without editing the numbers?

## M10 Portfolio
**Prompt**
> Build M10 from playbooks/05-portfolio.md. Read metrics only through v_latest_metrics. Ratings and alerts come from config. Missing data can never be Green. Fair-value changes need approval.

**Gate:** a 60-day-old cash figure shows STALE; runway 8.9 months alerts and 9.0 does not; a missing update turns Amber at day 30. **Your check:** one page per company you would take into a board meeting.

## M11 Challenge, drafts and red team
**Prompt**
> Build M11: `vc challenge` from playbooks/06-challenge.md in a separate context that cannot see the memo recommendation. Then `outbound/`: .eml export first, then Gmail drafts with a separate gmail.compose
> token and an approval bound to the hash of recipient, subject and body. Then run /red-team and fix what gets through.

**Gate:** editing one word after approval invalidates it; no send call exists in the code; every red-team case is blocked by code or database. **Your check:** the bear case makes you uncomfortable.

## M12 Dashboard, schedule and backup
**Install:** `uv sync --extra dashboard`
**Prompt**
> Build M12: a local Streamlit dashboard (pipeline, deal, portfolio, approvals), bound to 127.0.0.1 with usage statistics off. Weekly run through the operating system's scheduler. Nightly encrypted
> backup with the open-source tool restic, a tested restore command, and a logged erasure command for personal data.

**Gate:** restore into an empty folder and all tests pass. **Your check:** delete a test copy and restore it yourself.

## M13 Backtest, then live
Follow `docs/ACCEPTANCE_TEST.md`. **Prompt**
> Build M13: `vc backtest DIR` with a frozen date, web research off, names masked, a recognition check and a report per deal. Do not tune on the deals used for the final score.

**Gate:** the pass marks in the acceptance test. **Then:** run 5 live deals in parallel with your normal process. Rely on it only after you have compared both.

---
## After launch
| When | Do |
|---|---|
| Weekly | Skim the audit log and blocked queries; correct wrong extractions, which become test cases |
| Monthly | `uv lock --upgrade` on a branch, run all gates and `pip-audit`; test the restore |
| Quarterly | Trial a newer local model on `vc eval extraction`; switch only if the score improves; review LESSONS.md and CLAUDE.md for stale lines |

## When you get stuck
| Symptom | Likely cause | Try |
|---|---|---|
| The agent forgets rules | Session too long | `/wrap-session`, clear, restart |
| Same bug fixed twice | No test | Ask for a failing test first |
| Extraction misses the start of a deck | Context length too small | Check `vc doctor`, split by page |
| Excel shows zeros or blanks | File not recalculated | Run the LibreOffice step |
| Search returns 403 | JSON format not enabled | Check `infra/searxng/settings.yml` is mounted |
| Gmail stops after a week | OAuth app in Testing status | Sign in again, or ask for an Internal app |
