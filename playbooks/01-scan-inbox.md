# Scan inbox
**Input:** Gmail label or search (default `newer_than:7d has:attachment OR subject:(deck OR pitch OR intro)`), read-only.
1. [code] Fetch new message IDs since the last run. Skip processed ones. Save body and attachments to `~/vc-data/inbox/`.
2. [code] Reject by type and size: PDF, PPTX, DOCX, XLSX, CSV, PNG, JPG up to 50 MB. Never open archives, macros or links
   automatically. List "deck is behind a link" items for you to download.
3. [model] Classify each message: PITCH, WARM_INTRO, FOUNDER_UPDATE, OTHER. Return a one-line reason and the excerpt used.
4. [code] FOUNDER_UPDATE goes to playbook 05. OTHER is ignored and counted.
5. [code] Deduplicate: website domain exact, then legal name, then fuzzy name match 90 or more. A fuzzy match becomes a
   question, never an automatic merge.
6. [code] Run playbook 02 for each new company.
**Output:** ranked weekly pipeline: rank, company, stage, round, score range, recommendation, referrer, days waiting.
Warm intros show the referrer first, because replying late costs a relationship.
**Stop if:** the token has expired. Say so; do not report "no new pitches".
