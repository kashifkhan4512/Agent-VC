"""Reads the words of a deck: company name, what it does, sector, place, founders, and the main sections."""

from __future__ import annotations

import re
from pathlib import PurePath

from rapidfuzz import fuzz

from .extract import SECTIONS, SECTORS, STAGE, WEBSITE, Found
from .layout import PageLayout, Para

JUNK = re.compile(
    r"\b(pitch|deck|investor|presentation|final|draft|copy|version|company|overview|profile|teaser|confidential|v?\d+(\.\d+)*|"
    r"[0-9a-f]{8}|updated?|new|the|for|seed|round|series|pre|email|attachment|document|file|game|development)\b",
    re.I,
)
GENERIC = re.compile(
    r"pitch|deck|presentation|confidential|opportunity|overview|make in|thank|welcome|investor|featured|made\b|powering|^\W*20\d\d|"
    r"for the|introduc|surveillance|strictly|proposal",
    re.I,
)
LEGAL = re.compile(
    r"\b([A-Z][\w&'.-]+(?:\s+[A-Z][\w&'.-]+){0,3})\s+(?:pvt\.?|private|llp|inc\b|limited|ltd\.?|fz-?llc|llc)", re.I
)
VERB = re.compile(
    r"\b(?:(?:is|are) (?:an?|the|one|india['’]s|building)\b|designs?|builds?|makes?|provides?|offers?|helps?|crafts?|enables?|develops?|manufactures?|connects?|runs?|operates?|delivers?|sells?)\b"
)
ROLE = re.compile(
    r"\b(co-?founder|founder|ceo|coo|cto|cfo|chief \w+ officer|managing director|director|head of|chef)\b", re.I
)
ADVISOR = re.compile(r"advis(?:o|e)r|mentor|board member", re.I)
CITIES = (
    "Bengaluru|Bangalore|Mumbai|New Delhi|Delhi|Gurugram|Gurgaon|Noida|Hyderabad|Chennai|Pune|Ahmedabad|Kolkata|Jaipur|Kochi|Indore|"
    "Lucknow|Chandigarh|Surat|Coimbatore|Goa|Varanasi|Dubai|Abu Dhabi|Sharjah|Singapore|London|San Francisco|New York"
)
HEADS = {
    **SECTIONS,
    "problem": r"^(the )?(problem|challenge)|import(ed|s)? .*problem",
    "product": r"^(our )?(products?|solution|what we do|platform)\b|one roof|doing different|^what is ",
    "competition": r"competit(?:ion|ors\b|ive (?:landscape|analysis|position))",
    "business_model": r"(business|revenue) (model|streams?)",
    "go_to_market": r"go[- ]to[- ]market",
    "use_of_funds": r"use of funds|utili[sz]ation plan|fundrais\w* ?& ?uses",
    "why_now": r"why now|right market",
    "traction_note": r"^traction|what have we achieved|proven execution|past works",
    "regulatory": r"^(?:regulatory|licen[cs]\w+) (?:status|approv|landscape)",
    "ip": r"intellectual property|patents?\b",
    "risks": r"risk|swot",
    "exit_note": r"exit (opportunit|path|option)|road ahead",
}


def company_name(filename: str, layouts: list[PageLayout]) -> str:
    """Match the file name against names printed in the deck. Fall back to the largest words on page one."""
    stem = re.sub(r"[_\-.]+", " ", PurePath(filename).stem)
    stem = re.sub(r"(?<=[a-z])(?=[A-Z][a-z])", " ", stem) if " " not in stem.strip() and "Synth" not in stem else stem
    hint = " ".join(JUNK.sub(" ", stem).split())
    text = "\n".join(p.text for p in layouts)
    first = layouts[0].paras if layouts else []
    big = sorted(
        (p for p in first if re.search(r"[A-Za-z]{3}", p.text) and not GENERIC.search(p.text)), key=lambda p: -p.size
    )
    printed = [_tidy(p.text) for p in big if len(p.text) <= 45][:3]
    if hint and len(hint) >= 3:
        for name in printed:
            letters = "".join(w[0] for w in name.split())
            if (
                fuzz.token_set_ratio(hint.lower(), name.lower()) >= 90
                or hint.replace(" ", "").upper() == letters.upper()
            ):
                return _with_neighbour(name, big)
        legal = [_tidy(m[1]) for m in LEGAL.finditer(text) if m[1].lower().startswith(hint.split()[0].lower())]
        if legal:
            return min(legal, key=len)
        if len(re.findall(rf"\b{re.escape(hint)}\b", text, re.I)) >= 2:
            return _tidy(hint)
    if printed:
        return _with_neighbour(printed[0], big)
    legal = [_tidy(m[1]) for m in LEGAL.finditer(text)]
    return legal[0] if legal else (_tidy(hint) or PurePath(filename).stem)[:60]


def _with_neighbour(name: str, big: list[Para]) -> str:
    """SYNTHVOLT over SYSTEMS, in two sizes, is one name."""
    here = next((p for p in big if _tidy(p.text) == name), None)
    for p in big[:4]:
        if here and p is not here and len(name.split()) == 1 and len(p.text.split()) == 1 and p.text.isupper():
            if 0 < p.y0 - here.y0 < 1.8 * here.h and abs(p.x0 - here.x0) < 0.02:
                return f"{name} {_tidy(p.text)}"
    return name


def _tidy(text: str) -> str:
    text = re.sub(r"[®™©°*•]+", "", text).strip(" .,-–—|·")
    text = re.sub(r"\s+(pvt|private|ltd|limited|llp|inc)\.?$", "", text, flags=re.I)
    return " ".join(w.capitalize() if w.isupper() and len(w) > 3 else w for w in text.split())[:60]


def _person(text: str) -> str:
    """Names in capitals become normal; two letters such as "GC" are initials."""
    return " ".join(w.capitalize() if w.isupper() and len(w) > 2 else w for w in _tidy(text).split())


def extract_story(layouts: list[PageLayout], name: str) -> list[Found]:
    out: list[Found] = []
    token = name.split()[0].lower() if name else ""

    def add(topic: str, text: str, lines: list[str], page: int) -> None:
        out.append(Found(topic, None, None, "not stated", "\n".join(lines), page, text))

    if line := _one_liner(layouts, token, name):
        add("one_liner", *line)
    done: set[str] = set()
    for number, page in enumerate(layouts, 1):
        body = [p for p in page.paras if len(p.text) >= 35 and p.size < 0.05]
        tops = [p.text for p in page.paras if p.y0 < 0.13 and len(p.text) < 90] + [page.title()]
        for topic, rx in HEADS.items():
            if topic in done or not any(re.search(rx, t, re.I) for t in tops) or not body:
                continue
            best = sorted(body, key=lambda p: -len(p.text))[:3]
            best.sort(key=lambda p: (round(p.y0, 2), p.x0))
            done.add(topic)
            add(topic, shorten("\n".join(p.text for p in best), 640), [ln for p in best for ln in p.lines][:9], number)
        if any(re.search(r"\bteam\b|founders?|leadership|who we are", t, re.I) for t in tops) and "founder" not in done:
            people = _people(page)
            if people:
                done.add("founder")
                for text, lines in people:
                    add("founder", text, lines, number)
    full = [(n, p) for n, page in enumerate(layouts, 1) for p in page.paras]
    asks = [(n, p) for n, p in full if re.search(r"ask|raise|rais|fund|round", layouts[n - 1].title(), re.I)]
    if hit := next(((n, p, m) for n, p in asks if len(p.text) < 160 and (m := STAGE.search(p.text))), None):
        add("stage", re.sub(r"[- ]+", "_", hit[2][1].lower()), [hit[1].text], hit[0])
    sites = [(n, p, m) for n, p in full for m in WEBSITE.finditer(p.text) if "youtu" not in m[0].lower()]
    own = [s for s in sites if token and token[:5] in s[2][1].lower()]
    if own:
        n, p, m = own[0]
        add("website", m[1].lower().removeprefix("www."), [_line_with(p, m[0])], n)
    if spot := next(
        (
            (n, p, m)
            for n, p in full
            if len(p.text) < 120
            and (n <= 2 or n == len(layouts) or re.search(r"\bhq\b|headquart", p.text, re.I))
            and (m := re.search(rf"\b({CITIES})\b", p.text, re.I))
        ),
        None,
    ):
        add("location", spot[2][1].title(), [_line_with(spot[1], spot[2][0])], spot[0])
    if born := next(
        (
            (n, p, m)
            for n, p in full
            if (m := re.search(r"\b(?:est\.?|founded|since|incorporated)\D{0,14}((?:19|20)\d\d)\b", p.text, re.I))
            and (n <= 3 or token in p.text.lower())
        ),
        None,
    ):
        add("founded", born[2][1], [_line_with(born[1], born[2][1])], born[0])
    if sector := _sector(full):
        add("sector", *sector)
    return out


def shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("\n"))
    return cut[: end + 1].strip() if end > limit * 0.5 else cut.rsplit(" ", 1)[0].rstrip(" ,;:-–—&") + "..."


def _line_with(p: Para, text: str) -> str:
    return next((ln for ln in p.lines if text in ln), p.lines[0])


def _one_liner(layouts: list[PageLayout], token: str, name: str) -> tuple[str, list[str], int] | None:
    options = []
    names = {token, "".join(w[0] for w in name.split()).lower()} - {""}
    for number, page in enumerate(layouts[:8], 1):
        titled = token and token in page.title().lower()
        for p in page.paras:
            words = len(p.text.split())
            if not 5 <= words <= 70 or re.search(r"confidential|figures per|competitor", p.text, re.I):
                continue
            starts = any(re.match(rf"\W*{re.escape(n)}\b", p.text, re.I) for n in names)
            clear = starts and VERB.search(p.text) and not re.search(r"is likely|figures|slide", p.text, re.I)
            score = 6 * bool(clear) + 2 * starts + 1.5 * bool(titled) - 0.35 * number + min(words, 20) / 20
            if p.text.isupper():
                score -= 2  # a slogan, not a description
            if number == 1 and not starts:
                score += 1.2 + 20 * p.size
            options.append((score, p, number))
    if not options:
        return None
    _, p, number = max(options, key=lambda o: o[0])
    text, lines = p.text, p.lines[:4]
    if len(p.lines) > 1 and len(p.lines[0]) < 0.7 * len(p.lines[1]) and p.lines[1][0].isupper():
        text, lines = " ".join(p.lines[1:]), p.lines[1:5]  # the first line is a heading
    if (
        token
        and (m := re.search(rf"\b{re.escape(token)}\b(?=\s+\w+)", text, re.I))
        and 0 < m.start() < 80
        and text[: m.start()].isupper()
    ):
        text = text[m.start() :]  # a heading ran into the sentence
    if text.rstrip().endswith(","):  # the sentence carries on in the next box
        after = [q for q in layouts[number - 1].paras if 0 < q.y0 - p.y0 < 0.05 and abs(q.x0 - p.x0) < 0.02]
        if after:
            text, lines = f"{text} {after[0].text}", lines + after[0].lines[:2]
    text = shorten(re.split(r"(?<=[a-z)])\.\s", text)[0], 300)
    return text[:1].upper() + text[1:], lines, number


def _people(page: PageLayout) -> list[tuple[str, list[str]]]:
    """Name, role and background that share a column on a team slide."""
    people = []
    roles = [p for p in page.paras if ROLE.search(p.text) and p.y0 > 0.06]
    for r in roles:
        if ADVISOR.search(r.text) and not re.search(r"co-?founder|ceo", r.text, re.I):
            continue
        above = [
            p
            for p in page.paras
            if p is not r
            and 1 <= len(p.text.split()) <= 4
            and not ROLE.search(p.text)
            and not re.search(r"\d", p.text)
            and 0 < r.cy - p.cy < 0.12
            and (abs(p.cx - r.cx) < 0.05 or abs(p.x0 - r.x0) < 0.02)
        ]
        name = max(above, key=lambda p: p.y1, default=None)
        others = [q.y0 for q in roles if q is not r and q.y0 > r.y0 and abs(q.x0 - r.x0) < 0.08]
        floor = min(others, default=9.0)
        bio = [
            p
            for p in page.paras
            if p is not r
            and p is not name
            and -0.005 < p.y0 - r.y1 < min(0.07, floor - r.y1)
            and (abs(p.cx - r.cx) < 0.06 or abs(p.x0 - r.x0) < 0.03)
            and len(p.text) > 12
            and p.y0 < 0.52
        ][:1]
        who, role = _person(name.text) if name else "", r.text
        if not name and len(r.lines) > 1 and not ROLE.search(r.lines[0]) and len(r.lines[0].split()) <= 4:
            who, role = _person(r.lines[0]), " ".join(r.lines[1:])  # name and role were read as one block
        text = f"{who}, {role}".strip(", ") + (": " + " ".join(b.text for b in bio) if bio else "")
        lines = (name.lines if name else []) + r.lines[:4] + [ln for b in bio for ln in b.lines][:4]
        people.append((text[:320], lines))
    listed = _people_in_lines(page)
    return listed if len(listed) > len(people) else people[:6]


def _people_in_lines(page: PageLayout) -> list[tuple[str, list[str]]]:
    """A name on one line with the role on the next, as on slides where photos stand beside a text block."""
    placed = [(ln, p.x0) for p in page.paras for ln in p.lines]
    lines = [ln for ln, _ in placed]
    starts = [
        i
        for i, ln in enumerate(lines[:-1])
        if re.fullmatch(r"(?:Dr\.? )?[A-Z][\w'-]+(?: [A-Z][\w'.-]*){0,3}", ln.strip())
        and not ROLE.search(ln)
        and not re.search(r"\bteam\b|\bformer\b", ln, re.I)
        and abs(placed[i][1] - placed[i + 1][1]) < 0.05
        and not ADVISOR.search(lines[i + 1])
        and re.search(r"co-?founder|founder|ceo|coo|cto|director", lines[i + 1], re.I)
        and len(lines[i + 1]) < 60
    ]
    out: list[tuple[str, list[str]]] = []
    if not starts:
        return out
    for i, end in zip(starts, [*starts[1:], len(lines)], strict=True):
        part = lines[i : min(end, i + 5)]
        out.append((f"{_person(part[0])}, {part[1]}: {' '.join(part[2:])}"[:320].rstrip(": "), part))
    return out


def _sector(full: list[tuple[int, Para]]) -> tuple[str, list[str], int] | None:
    text = " ".join(p.text for _, p in full)
    counts = {s: len(re.findall(rx, text, re.I)) for s, rx in SECTORS.items()}
    if counts.get("gaming", 0) < 2:  # one mention of "real-money" does not make a gambling company
        counts["gaming"] = 0
    if counts.get("ai", 0):  # almost every deck says AI; it only wins when nothing else fits
        counts["ai"] = counts["ai"] // 3
    sector = max(counts, key=lambda s: counts[s])
    if not counts[sector]:
        return None
    n, p = next((n, p) for n, p in full if re.search(SECTORS[sector], p.text, re.I))
    m = re.search(SECTORS[sector], p.text, re.I)
    return sector, [_line_with(p, m[0] if m else "")], n
