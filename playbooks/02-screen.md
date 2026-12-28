# Screen
**Input:** one deck or email thread. **Output:** a one-page screen.
1. [code] Hash the file, extract text and tables per page, run OCR on image-only pages.
2. [model] Extract company, founders, sector, stage, round, valuation (pre or post), traction, ask, source, referrer, date.
   Each field carries an excerpt and page. Missing means UNKNOWN.
3. [code] Check that excerpts really occur in the page. Normalise lakh, crore and USD. Store as FOUNDER_CLAIM.
4. [code] Gates: hard exclusions, mandate, portfolio conflict. An exclusion hit ends the screen as PASS with its reason.
5. [code] Arithmetic tests on the deck: does growth match the figures shown, does market size multiply out, does ARR match
   MRR x 12, do percentages sum, is the round consistent with the valuation and dilution?
6. [model] Score the six dimensions 1-5 against the anchors in `config/scoring.yaml`, with claim IDs as reasons and a
   confidence level. No evidence means UNKNOWN, not 3.
7. [code] Compute the range. Unknown counts as 1 in the low score and 5 in the high score.
   *Example: team 4, market 4, product 3, traction unknown, economics 3, fund fit 4 gives 3.15 to 3.95.*
8. [code] Recommend from the thresholds. The model may argue against it, but cannot change it.
9. [model] Write the top 3 reasons, what would change the recommendation, and either a short respectful PASS reply or the
   5 questions that matter most. The questions target the unknowns with the largest weight.
10. [you] Approve the stage change and the draft.
**One-page layout:** recommendation and score range; what they do in 25 words; round; six-row score table; top 3 reasons;
what would change my mind; deck arithmetic problems; unknowns; questions or reply.
