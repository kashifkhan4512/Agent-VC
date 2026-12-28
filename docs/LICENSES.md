# Licences and real costs
**Version 0.3 uses only this short list** (plus what they depend on, pinned in `constraints.txt`): FastAPI, python-pptx, openpyxl, RapidFuzz, Typer, PyYAML, Pydantic (MIT);
Uvicorn, Jinja2, XlsxWriter, pypdf, HTTPX (BSD); python-multipart (Apache-2.0).
Added in 0.3 for reading decks: pypdfium2 (Apache-2.0 or BSD-3), RapidOCR and OpenCV (Apache-2.0), ONNX Runtime, python-docx (MIT), Pillow (MIT-CMU), NumPy and Shapely (BSD).
Shapely and OpenCV wheels bundle LGPL libraries (GEOS, FFmpeg). They are used unmodified, which is allowed. The OCR models ship inside the package, so nothing is downloaded. Build time only: pytest, Ruff, Hatchling (MIT).
The larger scan below covers the full design, including parts not built yet.

Checked 2026-12-22. The full dependency set (all extras plus dev tools, Python 3.12, Linux) resolved to 215 packages on PyPI. Classification uses the licence each package
declares. This is an engineering check, not legal advice.

| Group | Packages |
|---|---|
| MIT | 98 |
| BSD | 50 |
| Apache-2.0 | 44 |
| Other permissive (ISC, PSF, Unlicense) | 6 |
| MPL-2.0 (`certifi`) | 1 |
| **NVIDIA GPU libraries, proprietary or undeclared** | **16, removed by the CPU PyTorch setting in `pyproject.toml`** |

No GPL or AGPL Python package is in the set. `tqdm` is dual MPL-2.0 and MIT.
**Not verified:** the CPU PyTorch index was unreachable from the environment where this kit was prepared. After your first `uv lock`, run
`grep -ciE "nvidia|cuda" uv.lock`. Entries for the CPU variant itself are fine; `nvidia-*` packages are not.

| Program (not a Python package) | Licence | Note |
|---|---|---|
| Ollama | MIT | Has optional paid cloud features. Turn cloud off |
| Qwen3.5, Qwen3.8, Qwen4-35B-A3B; Gemma 4 | Reported as Apache-2.0 | Open the model card and confirm before use |
| LibreOffice | MPL-2.0 | |
| SearXNG | AGPL-3.0 | Run unmodified for yourself. Modified and offered to others over a network: publish the changes |
| Podman | Apache-2.0 | |
| restic | BSD-2-Clause | |
| OpenCode | MIT | |
| Claude Code | Proprietary, paid plan or API | Optional, build time only |
| Gmail API | Free service, not open source | Google's terms apply |

## What free does not cover
| Item | Cost | Free route |
|---|---|---|
| Computer and electricity | Yours | None |
| MCA company filings | Rs 100 per company, Rs 50 per LLP | Ask for filings in the data room, then spot-check |
| LinkedIn or startup databases | Usually paid | Your exports, news, company sites |
| Lawyer, accountant, technical expert | Paid | None. The agent only prepares their questions |

## Rule for new dependencies
Check the licence, check its transitive dependencies, add a row here, and prefer MIT, BSD or Apache-2.0. Reject anything "source available", non-commercial or trial-based.
