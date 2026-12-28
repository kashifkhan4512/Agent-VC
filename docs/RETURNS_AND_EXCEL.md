# Returns maths and Excel specification
## 1. Formulas
| Item | Formula |
|---|---|
| Post-money | pre-money + round size |
| Entry ownership | cheque / post-money (fully diluted, after the option pool in the round) |
| Ownership after later rounds | entry x (1 - d1) x (1 - d2) x ... where d includes any pool top-up |
| Pro-rata cheque | ownership before the round x round size |
| Fully diluted conversion price | preferred invested / its final ownership |
| MOIC | proceeds / total invested, including follow-ons |
| IRR | XIRR on dated cash flows, not MOIC^(1/years) once there are follow-ons |
| Probability-weighted MOIC | sum(probability x proceeds) / cost |
| Exit needed to return the fund | multiple x fund size / exit ownership, valid when everyone converts |

## 2. Liquidation waterfall (1x non-participating)
Each class takes the better of its preference or converting to common. Those choices depend on each other. Method:
1. Sort preferred classes by conversion price, lowest first.
2. Convert the next class if it then receives more than its preference. Stop at the first that does not.
3. Pay the remaining preferences, pari passu or by seniority as the terms say.
4. Split the rest among common and converted classes by ownership.

Support participating, capped and multiple preferences as separate cases with their own tests. Add transaction costs, debt and
unexercised options before equity.

## 3. Reference case (illustrative, not Blume terms)
Seed cheque $3M at $15M post = 20%. Later rounds dilute 20%, 15% and 10%, so 20% x 0.80 x 0.85 x 0.90 = **12.24%**.
Preferences: Seed 3, A 10, B 25, C 40 ($M).

| Exit ($M) | Who converts | Seed receives | MOIC | Simple "ownership x exit" |
|---|---|---|---|---|
| 30 | nobody | 1.15 | 0.38x | 3.67 (overstated 3.2 times) |
| 100 | Seed | 5.00 | 1.67x | 12.24 |
| 200 | Seed, A | 21.60 | 7.20x | 24.48 |
| 400 | Seed, A, B (C indifferent) | 48.96 | 16.32x | 48.96 |
| 1,000 | all | 122.40 | 40.80x | 122.40 |

Table uses pari passu preferences. With standard seniority the seed receives **nothing** at a $30M or $60M exit. All 14 cases are in
`tests/golden/returns_case_01.json`, checked by two separate methods.

**Two lessons for the memo**
- To return a $260M fund once from 12.24%, the exit must be about **$2.12 billion**. Put this on slide 11.
- Do not average IRRs. With exits of 30, 200, 400 and 1,000 at probabilities 60%, 25%, 12% and 3% after 7 years, expected
  proceeds are $15.64M, or 5.21x and **26.6%** IRR. Averaging the four IRRs gives 8.5%, which means nothing.

## 4. Workbook tabs
| Tab | Holds | Key checks |
|---|---|---|
| Summary | Recommendation inputs and headline outputs, scenario selector | Links only |
| Assumptions | Every input for bear, base, bull; status tag, source, date beside each | No blank source |
| Historicals | Reported figures by month, claim ID per row | Months continuous |
| Revenue Build | Drivers: customers x price, or volume x take rate | Ties to P&L |
| P&L and Cash | Monthly 24 months, then annual | Opening + flows = closing cash |
| Unit Economics | Contribution margin, CAC, payback, LTV | Same margin as P&L |
| Cap Table | Each round, pool, conversion | Ownership sums to 100% every round |
| Comparables | Multiple, date, source, FX date | No row without source and date |
| Returns | Waterfall by scenario, MOIC, IRR, weighted | Payouts sum to exit |
| Sensitivities | Exit x dilution, growth x entry price | Centre cell equals base case |
| Sources | Source list with claim IDs | Every ID resolves |
| Checks | All tests as TRUE/FALSE with one master cell | Master must be TRUE |

**Build rules**
- Selector: one cell with 1, 2 or 3 and `CHOOSE()` for live values. Label it.
- Sensitivities use direct formulas per cell. Excel data tables are not reliably handled by openpyxl and LibreOffice.
- Avoid functions that differ between Excel and LibreOffice, such as `LET`, `LAMBDA` and dynamic arrays.
- Blue inputs `0000FF`, black formulas `000000`. Units in the header of every block: INR crore or USD M.
- Probabilities sum to 100%. FX rate and date sit on Assumptions.
- openpyxl does not calculate. Before recalculation the file shows no values, so never read results from the unrecalculated file.

Recalculate: `soffice --headless --convert-to xlsx --outdir out/ model.xlsx`, then read with `data_only=True`.
Gate: no `#REF!`, `#DIV/0!`, `#NAME?` or `#VALUE!`, master check TRUE, and every output within 1e-6 (relative) of the Python engine.
