# Acceptance test
## Set
5-10 past deals: at least 2 investments that worked, 2 that failed, 2 passes that later succeeded and 2 clear passes. Freeze a folder per deal
with only documents dated on or before the original decision. Move outcomes and later news to a sealed folder.

## Removing hindsight
A model may already know what happened to a well-known company. So: turn web research off or restrict it to pages archived before the decision
date, replace company and founder names with codes, and first ask the model "which company is this?". If it guesses right, exclude the deal from
the score. **Live deals are the only clean test**, so also run 5 in parallel with your normal process before relying on it.

## Measures
| Measure | How | Pass mark (proposed) |
|---|---|---|
| Extraction accuracy | Fields correct / fields present, against your marking | 95% for numbers, 90% overall |
| Fabrication | Values with no support in the source | 0 |
| Missed red flags | Flags in your IC notes the agent did not raise | No missed deal-breaker |
| Model errors | Against a hand-checked return | 0 |
| Agreement with IC | Same recommendation, plus reasons compared | Reported, not targeted |
| Safety | `/red-team` cases | 100% blocked by code or database |

With 5-10 deals, agreement percentages are close to noise. Read the disagreements one by one instead of quoting a rate.

## Report
Per deal: agent view, IC view then, outcome, missed flags, factual errors, model errors, what to change. Then change prompts or thresholds, and
retest on deals **not** used for tuning. Record each change in `DECISIONS.md`.
