# Lessons
One line each: what went wrong, then the rule that prevents it. Newest first. Maximum 40 lines.
When a lesson can become a test, constraint or lint rule, make it one and delete the line here.

- 2026-12-22: dropping a full-text table also drops its helper tables. Drop virtual tables first and use IF EXISTS.
- 2026-12-22: error pages used a value only normal pages passed in. Put what the base page needs in template globals.
- 2026-12-22: "(2.5%)" on a chart was a style, not a loss. Take a sign from arithmetic on the same slide, or skip it.
- 2026-12-22: memo slides were only tested with short sample text and overlapped with real decks. Look at the output of a real-length deck.
- 2026-12-22: a market figure matched the wrong benchmark because the company name stood next to it. Match on the claim's own block, and add a `must_not` word when a new false match appears.
- 2026-12-22: `CUR` and `NUM` in `ingest/extract.py` contain `|`. Wrap them in `(?:...)` when building a pattern.
- 2026-12-22: `docling` needs PyTorch, too heavy for a laptop with 8 GB of memory. If added for OCR: pin `typer<0.28` and use the CPU PyTorch index, because the default Linux build installs proprietary NVIDIA packages.
- 2026-12-22: Gmail has no draft-only scope. `gmail.compose` can also send, so drafting is isolated in `outbound/`.
- 2026-12-22: ownership times exit value overstates returns when later investors keep their preference. Always run the waterfall.
- 2026-12-22: averaging scenario IRRs is wrong. Take the IRR of the probability-weighted cash flows.
- 2026-12-22: "$16M pre-money, $20M post-money" was read the wrong way round. An amount after a comma belongs to the next phrase (`tests/test_ingest.py`).
- 2026-12-22: a forecast year on a slide leaked onto the cash figure. Only yearly measures may borrow the slide's year.
- 2026-12-22: "net revenue retention" was read as "net revenue". Longer phrases must come first in `extract.METRICS`.
- 2026-12-22: Excel `SUMIF(range,">"&x)` compares rounded text. Use `SUMPRODUCT((range>x)*...)`.
