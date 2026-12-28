# Project state
Keep this under 60 lines. Overwrite, do not append. History belongs in git.

**Updated:** 2026-12-22
**Version:** 0.5, search that opens the exact spot, memo shaped by each deck, own model, ready to host
**Phase:** presentable. Next modules wait for the investor's answers

## Works now
- Search (`search.py`, `ingest/slides.py`), Ctrl K, filters such as "revenue over 10 crore"; memo sections chosen by `memo/storyline.py`
- Own model over the common chat interface (`llm/gateway.py`), sign-in (`web/auth.py`), clean-up and backup (`storage.py`), server files (`deploy/`)
- Report page (`report.py`, `web/graphs.py`), ratios (`analysis/metrics.py`), question box (`ask.py`), sliders (`finance/whatif.py`), slide browser (`ingest/slides.py`)
- Model and memo build after upload; missing price or sales give a marked example and no verdict
- Reader (`ingest/layout, figures, story, market`): PDF, Word, PowerPoint, picture slides; background jobs with progress
- Library: cards, table, board, search, compare, star, archive, notes, Excel export, slide viewer, fix a figure
- Fact check (`analysis/factcheck.py`): market claims against public sources with margin of error, and the deck against itself; `/fact-check` agent
- Mailbox import (`ingest/mailbox.py`): Takeout .zip, .mbox, .eml, forwarded bundles; the investor ticks what is read
- Own workspace (`start.bat`, `~/vc-data`) apart from the demo; fund rules form in Settings; Gmail guide and Help pages
- Inbox scan from saved .eml files, deck upload (PDF, PPTX, XLSX, CSV, text), screen with score range, ranked pipeline
- Evidence log, conflict handling, independent-source form, beliefs, red flags, requests, call guides
- 12-tab Excel model proven against Python, 7 to 15 slide deck with traced figures, browser slide show and sheet viewer
- Challenge, portfolio dashboard, approvals, .eml drafts, search gate, audit log, demo reset

## Not built yet, in suggested order
1. M3b: measure reading accuracy on decks the rules never saw (`vc eval`)
2. M5: live Gmail, read-only
3. M8b: monthly model for the first 24 months, working capital and tax
4. M6: automatic web research (the gate exists; today the investor opens searches)
5. M12: scheduled weekly run, encrypted backup, separate users
6. M13: backtest on past deals

## Next step
- Ask the investor for the answers in `docs/QUESTIONS.md`, then `/build-module M3b`

## Open risks
- Mailbox sorting is tested on an invented mailbox, not a real Takeout file. The Gmail guide's button names can go out of date
- The reader was tuned on five real decks, so its accuracy on others is unknown
- Most market benchmarks came from public summaries, not the paid reports. Definitions differ between firms
- PowerPoint files still use the older text reader
- The screen rubric is written by us, not learned from the fund's past decisions
- Exit multiple, later rounds and probabilities are judgement until comparables are sourced
- The model path is tested with a stand-in, not with a real model or server
- The container images have not been built, and nothing is deployed
