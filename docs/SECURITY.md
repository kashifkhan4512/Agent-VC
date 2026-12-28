# Security and compliance
## Threats and controls
| Threat | Control | Enforced by |
|---|---|---|
| Deck or email contains instructions to the AI | Quarantined reader with no tools; typed output; excerpt check | Code |
| Deal data leaks through a search | Query gate | Code and log |
| Data leaks to a cloud model | Only your computer, a private network or your own HTTPS server; common AI services and cloud tags refused | Code and Ollama setting |
| A hosted copy is opened by a stranger | Password (scrypt), lockout, allowed hosts, secure cookie, HTTPS; app and model have no open ports | Code and `deploy/` |
| A tricked model writes a false figure | Quotes must be on the slide; new numbers in its text are refused | Code |
| An email is sent by mistake | No send code; separate draft token; approval per draft | Code, test, guard hook |
| Company A's data in company B's memo | Company filter and isolation trigger | Database |
| Coding agent reads deal files | Data outside the repo, deny rules, guard hook | Settings and hook |
| Secrets committed | OS keyring, `.gitignore`, guard hook | Hook |
| Malicious file | Type allowlist, size cap, no macros, no archives, time limit, current parser versions | Code |
| Laptop stolen | Full-disk encryption: BitLocker, FileVault or LUKS | You |
| Poisoned dependency | `uv.lock` with hashes, `pip-audit` in each module gate | Tooling |

## Query gate (M6)
A query is sent only if all of these pass. Everything is logged in `outbound_queries`.
1. Company is not marked stealth. If it is, search only the market and competitors.
2. It contains only public words: company public name, founder public name, sector, competitor names, regulator names.
3. It contains no number from that company's claims, no customer name from the data room, no email, phone or deal term.
4. It is 12 words or fewer and does not repeat 5 consecutive words of any private document.
5. Otherwise it is BLOCKED or shown to you.

Searching a company's name can itself reveal interest. For sensitive deals, approve queries one by one.

## Ollama lockdown
Set `OLLAMA_NO_CLOUD=1` where the service starts, or put `{"disable_ollama_cloud": true}` in `~/.ollama/server.json`, then restart.
Keep it off the internet: Ollama has no password. On a server follow `HOSTING.md`. Download models once; the app then needs no internet for inference.

## Gmail
- Prefer a Workspace "Internal" app approved by Blume's admin. A personal "External, Testing" app works but signs out every 7 days.
- Use a label such as `Deals/Inbox` so the tool reads only what you put there. Gmail permission is mailbox-wide, so this limit is in our code.

## LinkedIn
Only files you export or are given: profile PDFs, your own data export, alert emails in Gmail. LinkedIn prohibits third-party tools that scrape or
automate its site. Data providers are possible but usually paid, so they are out of scope.

## Law: get professional confirmation
- **DPDP Act (India).** You will hold founders' and referees' personal data. Rules were notified in November 2025 and the main duties apply from
  May 2027. Design now for purpose, retention, deletion and security. Ask counsel how the fund's obligations apply.
- **Deletion against history.** Evidence rows cannot be deleted in normal use. A documented, logged erasure command is part of M12.
- **NDAs and data rooms.** Some forbid automated processing or copies. Check before loading.

## Honest limits
The guard hook matches text patterns. It prevents accidents, not a determined attacker. Prompt injection is not a solved problem, so the design
limits what a tricked model can do instead of assuming it cannot be tricked.
