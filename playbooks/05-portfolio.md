# Portfolio update
1. [code] Take founder updates from Gmail or uploads and match them to a portfolio company.
2. [model] Extract metrics with period, unit, excerpt. [code] Check excerpts, normalise, store with `as_of` and source.
3. [code] Read only through `v_latest_metrics`, which carries age. Older than 45 days shows as STALE with its date.
4. [code] Compute growth, burn (3-month average), runway, plan variance, MOIC, ownership and remaining reserves.
5. [code] Rating:
   - **Red:** runway under 9 months, or plan missed by over 20% for two periods, or a key leader left with no cover.
   - **Amber:** any single alert, or an update 30+ days late, or a key metric missing or stale.
   - **Green:** none of these and all key metrics current. Missing data can never be Green.
6. [model] Compare with the memo: each belief is HOLDING, BROKEN or OPEN, with claim IDs.
7. [you] Approve any fair-value change. The agent proposes and shows the basis; it never marks up on its own.
**Output:** monthly dashboard, one page per company, follow-on recommendation, board questions.
**Follow-on test:** would we invest today at this price with no prior holding? Show the return on the new money alone.
