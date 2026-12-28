# Diligence
**Start:** [model] proposes, [you] confirm the 3-5 beliefs that must be true. Each needs a disproof test: "We are wrong if ...".
Work that does not test a belief or a legal must-have waits.

| Area | Key questions | Evidence to seek | Free route |
|---|---|---|---|
| Team | Founder-market fit, gaps, vesting, past exits | Reference calls, filings | MCA director data, CV or LinkedIn PDF they give you |
| Market | Bottom-up size, why now, profit pool | Buyers x price x frequency | Ministry, RBI and industry data; listed peers' filings |
| Product | Does the demo do what the deck says, platform risk | Live demo, docs, code review | Public docs, status pages, app reviews |
| Competition | Direct, indirect, incumbents, global analogues, failures | Win and loss calls | Web research through the query gate |
| Customers | Retention, concentration, willingness to pay | 5+ calls, invoices | You choose and call them; the agent writes the guide |
| Financials | Revenue quality, cohorts, CAC, payback, burn multiple | Bank statements, GST returns, ledgers | Data room; computed in code |
| Legal | Cap table, IP assignment, related parties, litigation, FEMA, DPDP, licences | Filings, agreements | MCA master data (free, login), eCourts; filings cost Rs 100 per company |
| Deal | Terms, preference stack, dilution, exit routes | Term sheet | `finance/` engine |

**Steps**
1. [code] Create the evidence log from every deck claim. Rank by effect on the beliefs times uncertainty.
2. [model] Turn each top claim into a public search question. [code] The query gate checks it. [you] approve flagged ones.
3. [code] Fetch pages. [model] Extract evidence with excerpts. [code] Mark independence by source type, not by model opinion.
4. [code] Promote claims only where the database allows it. When sources conflict, keep both and record which one is
   relied on and why. Default order: audited or filed, bank or tax record, independent report, founder document, founder statement.
5. [model] Propose red flags with severity, likelihood, mitigation, deal-breaker yes/no and expert needed.
6. [model] Set belief verdicts: OPEN, HOLDING or BROKEN, citing claim IDs.
**Output:** evidence log, belief table, red-flag register, data-room request list, next founder questions, reference and
customer call guides, and a list for the lawyer, accountant and technical expert.
**Stop if:** a deal-breaker is VERIFIED. Tell the investor at once instead of finishing the checklist.
