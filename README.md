# VC agent
A working venture investment assistant that runs on your own computer with free, open-source tools. It reads decks, screens them, tests the claims, builds an Excel model
and a PowerPoint memo, and tracks a portfolio. It prepares decisions. You make them.

**Version 0.5** reads real PDF, Word and PowerPoint decks, including slides that are only pictures. It was tuned on five real decks. Accuracy on others is not measured yet,
so check each figure against its slide (press the page link) before you use it.

## Start here
| You want to | Double-click |
|---|---|
| Use your own emails and decks | **`start.bat`** |
| Show the demo with invented companies | **`start-demo.bat`** (clears the demo each time) |

The first run installs what it needs. The app opens in your browser at http://127.0.0.1:8765. Keep the black window open while you work, and close it to stop.
Your own data is kept in the `vc-data` folder in your user folder. The demo uses `demo-data`. They never mix.

## Add your decks
Open **Add decks** and drop in all your PDF, Word or PowerPoint files at once. Reading, checking, the model and the memo all happen by themselves. **Deals** then shows them as cards, a table or a board. You can search, sort, compare up to five,
star, archive, add notes and export everything to Excel. If the reader got a figure wrong, press **Fix** in **All facts**. The old value stays in the history.

## Search everything
The search bar is at the top of every page (**Ctrl K**). A result opens the slide with the exact spot marked. Inside a deal it searches that deal; change the box beside it to search all.
Try `exports`, `patents`, `revenue over 10 crore`, `highest valuation` or `is it expensive?`. Small typing mistakes are fine.

## Read a deal
Click a company. The **Report** page has everything in plain words: the answer, the business, the numbers, how far to trust them, what you could earn, what could go wrong and what to ask.
- **Memo**: written from this deck, 7 to 15 slides, ready to present or download as PowerPoint. Each figure links to its source. **Model**: sliders for price, sales and risk, with charts, and the Excel file.
- **Slides**: each slide with every figure found on it. **Larger text**: button in the side bar. Point at a dotted word to see what it means.
- If the deck leaves out the price, the round or the sales, the model uses a marked example and gives no verdict. Type the missing figure on the Report page and everything updates.

## Check the claims
The **Fact check** tab compares the deck's market figures with public sources and shows the margin of error. It also tests the deck against its own numbers.
For claims with no source, type `/fact-check` in the Claude Code panel. The agent searches the web and saves what it finds. It sees only public questions, never the company or its deck.

## Add emails from Gmail
Open the app and press **Help**, then **How to get emails from Gmail**. It shows each click. Then drop the file on **Add decks**.
It accepts the Google Takeout `.zip` as it is, a `.mbox` file, saved `.eml` emails, or a deck. You tick which emails are read. The rest are deleted from the app.

In VS Code: press **Ctrl+Shift+B** to run the demo, or **F5** to run it with the debugger.

## Your own model and your own server (optional)
The app needs neither. In **Settings** you can connect a free model that you run yourself, on this computer or your server. To host the app, see `docs/HOSTING.md`.

## Show it
Follow `docs/DEMO_SCRIPT.md`.

## Keep building with Claude Code
Open this folder in VS Code and open the Claude Code panel. It reads `CLAUDE.md` by itself. Good first messages:
- "Read memory/STATE.md and tell me what is next."
- `/build-module M3b`
- `/verify-module`

## Commands
| You want | Web | Terminal (`.venv\Scripts\vc.exe ...`) |
|---|---|---|
| Scan inbox | Deals, Scan inbox | `scan-inbox` |
| Screen a deck | Add decks, drop the deck | `screen FILE` |
| Diligence | Diligence tab | `diligence NAME` |
| Build memo | Built by itself, see the Memo tab | `memo NAME` |
| Portfolio update | Portfolio | `portfolio` |
| List claims with no source | Fact check tab | `facts todo` |
| Read saved decks again after an update | More, Read again | `read-again` |
| Challenge a deal | Challenge tab | `challenge NAME` |

## Where things are
`src/` code, `schema/` database rules, `config/` settings, `tests/` tests, `samples/` invented decks, `playbooks/` what each command must do,
`docs/` design and decisions, `memory/` where the project stands. 
