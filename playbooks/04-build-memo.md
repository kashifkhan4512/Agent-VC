# Build memo
**Needs:** confirmed beliefs, an evidence log, terms, and no BLANK required fund field.
1. [you] Confirm the inputs sheet: entry terms, scenarios, probabilities, dilution path. Each has a source or is an ASSUMPTION.
2. [code] Build the Excel file per `docs/RETURNS_AND_EXCEL.md`. Recalculate. All checks must pass before the deck starts.
3. [model] Write slide titles as conclusions, and bullets that reference claim IDs and cell tokens. No typed numbers.
4. [code] Render the deck, resolve tokens, add the source footer (`Returns!C12`, claim ID, status tag).
5. [code] Reconcile: every number on every slide maps to a cell or a claim. Unmapped numbers fail the build.
6. [model] Run playbook 06 and place its result in slides 12-14.

| # | Slide | Must contain |
|---|---|---|
| 1 | Recommendation | INVEST, INVEST WITH CONDITIONS or PASS; terms; conviction |
| 2 | Thesis | 3-5 beliefs with verdicts |
| 3 | Company and product | What it does, for whom, proof it works |
| 4 | Team | Fit, gaps, references done and not done |
| 5 | Market and why now | Bottom-up sizing with its formula |
| 6 | Traction and cohorts | Status tag on each figure |
| 7 | Unit economics | Contribution margin, CAC, payback, sensitivity |
| 8 | Competition and moat | Including who failed and why |
| 9 | Financial plan | Founder case against our case |
| 10 | Valuation | Comparables with dates, or "not found" |
| 11 | Returns | MOIC, IRR, probability-weighted, exit needed to return the fund |
| 12 | Risks and mitigants | Top 5 by severity x likelihood |
| 13 | Pre-mortem | "It is 2031 and this failed because ..." |
| 14 | Open diligence | Item, owner, effect on the decision |
| 15 | Decision requested | Exact approval sought and conditions |

**No hedging rule:** the recommendation is one of three words. Uncertainty goes in conviction and conditions. If key
evidence is missing, the answer is PASS or INVEST WITH CONDITIONS that name it, not a vague maybe.
