# Playbooks: the product specification
Each file defines one investor command: inputs, steps, outputs, stop conditions. They serve three purposes: the coding
agent builds from them, prompts are derived from them, and the backtest scores against them.

| You type | CLI | Playbook | Built in |
|---|---|---|---|
| Scan inbox | `vc scan-inbox` | 01 | M5 |
| Screen [deck] | `vc screen FILE` | 02 | M4 |
| Diligence [company] | `vc diligence NAME` | 03 | M7 |
| Build memo [company] | `vc memo NAME` | 04 | M8, M9 |
| Portfolio update | `vc portfolio` | 05 | M10 |
| Challenge this deal | `vc challenge NAME` | 06 | M11 |

Step types: **[code]** deterministic, **[model]** local LLM returning typed JSON, **[you]** human decision.
Every output ends with: what could not be verified, assumptions used, sources with dates, model and config version.
