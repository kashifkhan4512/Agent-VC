# Mind maps
These render on GitHub, in VS Code with a Mermaid extension, and in Obsidian.

## 1. The whole agent
```mermaid
mindmap
  root((VC agent))
    Sourcing
      Gmail read only
      Uploaded decks
      LinkedIn exports
      Dedupe and conflicts
      Score range 1 to 5
      PASS TRACK or MEETING
    Diligence
      Beliefs to disprove
      Evidence log
      Red flags
      Data room list
      Expert questions
    Memo
      Excel first
      Deck reads cells
      Bear base bull
      Waterfall
      Pre mortem
    Portfolio
      Founder updates
      Stale marking
      Green Amber Red
      Beliefs held or broken
    Trust
      Four claim tags
      You approve
      No sending
      Audit log
```

## 2. Coding memory: what the coding agent loads, and when
```mermaid
mindmap
  root((Coding memory))
    Every session
      CLAUDE.md rules
      STATE.md now and next
      LESSONS.md mistakes
    When touching a file type
      python rule
      llm rule
      finance rule
      tests rule
    When doing a task
      build module
      verify module
      wrap session
      red team
    When a question comes up
      ARCHITECTURE
      DECISIONS
      SECURITY
      GLOSSARY
    Never needs memory
      Database constraints
      Tests
      Guard hook
```

## 3. How evidence becomes trusted
```mermaid
stateDiagram-v2
  [*] --> FOUNDER_CLAIM: deck, call or data room
  [*] --> UNKNOWN: nothing found
  [*] --> ESTIMATE: our method shown
  UNKNOWN --> FOUNDER_CLAIM: founder answers
  FOUNDER_CLAIM --> VERIFIED: independent source supports it
  ESTIMATE --> VERIFIED: independent source supports it
  VERIFIED --> [*]: frozen, new facts need a new claim
```

## 4. Build order
```mermaid
flowchart LR
  M0[M0 Setup] --> M1[M1 Core] --> M2[M2 Model] --> M3[M3 Ingest] --> M4[M4 Screen]
  M4 --> M5[M5 Gmail]
  M4 --> M6[M6 Research] --> M7[M7 Diligence]
  M7 --> M8[M8 Excel] --> M9[M9 Deck] --> M11[M11 Challenge]
  M5 --> M10[M10 Portfolio]
  M10 --> M12[M12 Dashboard] --> M13[M13 Backtest]
  M11 --> M12
```
Build in number order. The arrows show what truly depends on what, in case you must reorder.

## 5. Trace one number
```mermaid
flowchart LR
  A[Deck page 9] -->|excerpt| B[Claim 214: FOUNDER_CLAIM]
  F[Filing] -->|contradicts| B
  B --> C[Assumptions tab, our case]
  C -->|formula| D[Returns tab]
  D -->|cell token| E[Slide 11]
```
