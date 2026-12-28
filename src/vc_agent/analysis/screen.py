"""One-page screen: gates, six scored dimensions, a score range and a recommendation.

Scores come from the written rubric below, so the same deck always gets the same score.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import asdict, dataclass, field

from ..core import repo
from ..core.config import fact, scoring
from .facts import Check, Facts, arithmetic_checks, fmt, show, usd_m

RUBRIC_VERSION = "rubric-1"
NAMES = {
    "team": "Team",
    "market": "Market",
    "product": "Product and differentiation",
    "traction": "Traction",
    "economics": "Economics",
    "fund_fit": "Fund fit",
}
STOP = set("the and for with from that this into our are using based platform company software india indian".split())


@dataclass
class Score:
    dimension: str
    value: int | None  # None means UNKNOWN
    confidence: str
    reason: str
    claim_ids: list[int] = field(default_factory=list)


@dataclass
class Screen:
    company_id: int
    name: str
    recommendation: str
    low: float
    high: float
    scores: list[Score]
    reasons: list[str]
    change_my_mind: str
    questions: list[str]
    gates: list[str]
    banners: list[str]
    checks: list[Check]
    warnings: list[str]


def run_screen(con: sqlite3.Connection, company_id: int) -> Screen:
    """Score a company from its claims and store the result."""
    result = evaluate(con, company_id)
    _save(con, Facts(con, company_id), result)
    return result


def evaluate(con: sqlite3.Connection, company_id: int) -> Screen:
    """Score a company from its claims without storing anything."""
    f = Facts(con, company_id)
    cfg = scoring()
    scores = [_team(f), _market(f), _product(f), _traction(f), _economics(f), _fund_fit(f)]
    w = cfg["weights"]
    low = sum(w[s.dimension] * (s.value or cfg["unknown_low"]) for s in scores)
    high = sum(w[s.dimension] * (s.value or cfg["unknown_high"]) for s in scores)
    stop, gates, banners = _gates(con, f)
    unknown = [s for s in scores if s.value is None]
    rec = recommend(low, high, len(unknown), stop)
    checks = arithmetic_checks(f)
    reasons = _reasons(scores, w, gates if stop else [], checks)
    return Screen(
        company_id,
        f.company["brand_name"],
        rec,
        round(low, 2),
        round(high, 2),
        scores,
        reasons,
        _change(scores, w, stop, gates),
        questions(f, scores, checks),
        gates,
        banners,
        checks,
        _warnings(con, company_id),
    )


def recommend(low: float, high: float, unknown: int, excluded: bool) -> str:
    """Apply the thresholds in config/scoring.yaml."""
    t = scoring()["thresholds"]
    if excluded or high <= t["pass_max_high"]:
        return "PASS"
    if low >= t["take_meeting_min_low"] or (unknown == 1 and (low + high) / 2 >= t["take_meeting_min_low"]):
        return "TAKE_MEETING"
    return "TRACK"


def _clamp(x: float) -> int:
    return max(1, min(5, round(x)))


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _confidence(f: Facts, ids: list[int]) -> str:
    status = [c["status"] for c in f.all if c["id"] in ids]
    if status and all(s == "VERIFIED" for s in status):
        return "HIGH"
    return "MEDIUM" if len(ids) >= 2 else "LOW"


def _team(f: Facts) -> Score:
    people = f.many("founder")
    if not people:
        return Score("team", None, "LOW", "The deck does not describe the founders.")
    text = " ".join(p["statement"] for p in people)
    sold = bool(re.search(r"\b(exit|acquired|sold (it|to)|previously founded|second[- ]time)\b", text, re.I))
    years = max((int(n) for n in re.findall(r"(\d+)\+?\s+(?:years|yrs)", text)), default=0)
    tech = bool(re.search(r"\b(cto|engineer|phd|iit|scientist|technolog)\w*", text, re.I))
    commercial = bool(re.search(r"\b(sales|ceo|operations|business|commercial|growth)\b", text, re.I))
    value = 2 + sold + (years >= 7) + (tech and commercial) - (len(people) == 1)
    good = [
        t
        for ok, t in (
            (sold, "a previous exit or company"),
            (years >= 7, f"{years} years of relevant work"),
            (tech and commercial, "both technical and commercial skills"),
        )
        if ok
    ]
    reason = f"{len(people)} founder{'s' * (len(people) > 1)} described" + (
        f", with {', '.join(good)}" if good else ", with no clear edge shown"
    )
    ids = [p["id"] for p in people]
    return Score("team", _clamp(value), "LOW", reason + ". Background is not yet checked.", ids)


def _market(f: Facts) -> Score:
    size, why = f.num("market_size"), f.text("why_now")
    ids = [i for i in (f.cid("market_size"), f.cid("why_now")) if i]
    if not ids:
        return Score("market", None, "LOW", "No market size and no reason why now is the right time.")
    dated = bool(re.search(r"\b20\d\d\b|mandate|regulat|rule|policy", why, re.I))
    value = (
        2
        + (1 if why else 0)
        + (1 if dated else 0)
        + (1 if size and size >= 1000 else 0)
        - (1 if size and size < 200 else 0)
    )
    parts = [
        f"the deck claims a {show(f.by['market_size'])} market" if size else "the deck gives no market size",
        "names a dated trigger" if dated else ("gives a general why-now" if why else "gives no why-now"),
    ]
    return Score(
        "market", _clamp(value), _confidence(f, ids), f"{_cap(' and '.join(parts))}. No bottom-up sizing seen.", ids
    )


def _product(f: Facts) -> Score:
    ids = [i for i in (f.cid("product"), f.cid("ip"), f.cid("competition")) if i]
    if not ids:
        return Score("product", None, "LOW", "The deck does not explain what makes the product hard to copy.")
    ip = bool(re.search(r"patent|proprietary|exclusive|granted", f.text("ip") + f.text("product"), re.I))
    rivals = bool(f.text("competition")) and not re.search(r"no (direct )?compet", f.text("competition"), re.I)
    value = 2 + ip + rivals + bool((f.num("nrr") or 0) >= 110)
    reason = ("Claims protected technology" if ip else "No protected technology shown") + (
        " and names its competitors" if rivals else ", and competitors are missing or denied"
    )
    return Score("product", _clamp(value), _confidence(f, ids), reason + ".", ids)


def _traction(f: Facts) -> Score:
    pct, ids, how = f.growth()
    if pct is None:
        return Score("traction", None, "LOW", "Growth cannot be worked out from the deck.")
    churn, nrr = f.num("churn"), f.num("nrr")
    value = 4 if pct >= 100 else 3 if pct >= 40 else 2 if pct >= 0 else 1
    value += (1 if (nrr or 0) >= 110 and pct >= 100 else 0) - (1 if (churn or 0) > 25 else 0)
    ids += [i for i in (f.cid("churn"), f.cid("nrr")) if i]
    retention = (
        f"annual churn {churn:.0f}%"
        if churn is not None
        else (f"net retention {nrr:.0f}%" if nrr else "retention not disclosed")
    )
    if churn is None and nrr is None:
        value = min(value, 3)
    note = ""
    if any(
        not c.ok and set(c.claim_ids) & {f.cid("revenue"), f.cid("growth"), f.cid("arr")} for c in arithmetic_checks(f)
    ):
        value, note = min(value, 2), " Capped at 2 because the revenue figures disagree."
    return Score(
        "traction", _clamp(value), _confidence(f, ids), f"Revenue growth {pct:.0f}% ({how}), {retention}.{note}", ids
    )


def _economics(f: Facts) -> Score:
    margin, payback = f.num("gross_margin"), f.num("payback")
    ids = [i for i in (f.cid("gross_margin"), f.cid("payback")) if i]
    ebitda = f.num("ebitda_margin")
    if not ids and ebitda is not None:
        value = 4 if ebitda >= 15 else 3 if ebitda >= 0 else 2
        return Score(
            "economics",
            value,
            "LOW",
            f"EBITDA margin {ebitda:.0f}%. Gross margin and payback are not given.",
            [f.cid("ebitda_margin") or 0],
        )
    if not ids:
        return Score("economics", None, "LOW", "No gross margin or payback period is given.")
    value = 3.0
    if margin is not None:
        value += 1 if margin >= 60 else -1 if margin < 25 else 0
    if payback is not None:
        value += 1 if payback <= 12 else -1 if payback > 24 else 0
    text = [
        f"gross margin {margin:.0f}%" if margin is not None else "gross margin unknown",
        f"payback {payback:.0f} months" if payback is not None else "payback unknown",
    ]
    return Score("economics", _clamp(value), _confidence(f, ids), f"{_cap(', '.join(text))}.", ids)


def possible_ownership(f: Facts) -> tuple[float, float] | None:
    """Largest cheque we could write in this round (USD million) and the ownership it buys."""
    size, pre = f.by.get("round_size"), f.by.get("valuation_pre")
    cheque = fact("mandate.initial_cheque_usd_m")
    raising, worth = usd_m(size) if size else None, usd_m(pre) if pre else None
    if not raising or not worth or not cheque.known:
        return None
    amount = min(cheque.value[1], raising)
    return amount, amount / (worth + raising) * 100


def _missing_fit(f: Facts, target: bool) -> str:
    gone = [t for k, t in (("round_size", "the round size"), ("valuation_pre", "the pre-money price")) if k not in f.by]
    if not target:
        gone.append("your ownership target, which you can add in Settings")
    return f"Not known yet: {', and '.join(gone) if len(gone) < 3 else ', '.join(gone)}."


def _fund_fit(f: Facts) -> Score:
    ids = [i for i in (f.cid("stage"), f.cid("round_size"), f.cid("valuation_pre")) if i]
    own, target = possible_ownership(f), fact("mandate.target_ownership_pct")
    stage = f.text("stage")
    if own is None or not target.known:
        return Score("fund_fit", None, "LOW", _missing_fit(f, target.known), ids)
    amount, pct = own
    value = 5 if pct >= target.value else 3 if pct >= 0.6 * target.value else 1
    if stage and stage not in (fact("mandate.stages").value or []):
        value = min(value, 2)
    if amount < fact("mandate.initial_cheque_usd_m").value[0]:
        value = min(value, 2)
    return Score(
        "fund_fit",
        value,
        "MEDIUM",
        f"A ${amount:.1f}M cheque buys {pct:.0f}% against a {target.value}% target ({target.status.lower()}).",
        ids,
    )


def _gates(con: sqlite3.Connection, f: Facts) -> tuple[bool, list[str], list[str]]:
    """Return (stop, messages, banners). Only a hard exclusion stops a screen."""
    stop, messages, banners = False, [], []
    text = " ".join([f.text("one_liner"), f.text("product"), f.text("sector"), f.text("problem")]).lower()
    exclusions = fact("mandate.hard_exclusions")
    if not exclusions.known:
        banners.append("Your never-invest list is empty, so it was NOT checked. Add it in Settings.")
    for rule in exclusions.value or []:
        if all(word in text for word in re.split(r"[\s-]+", rule.lower())):
            stop = True
            messages.append(f"Hard exclusion: {rule}.")
    holdings = repo.rows(
        con, "SELECT c.* FROM companies c JOIN holdings h ON h.company_id = c.id WHERE c.id <> ?", (f.company_id,)
    )
    if not holdings:
        banners.append("Conflicts with companies you own were NOT checked, because no portfolio is loaded.")
    for h in holdings:
        theirs = " ".join(
            r["statement"]
            for r in repo.rows(con, "SELECT statement FROM claims WHERE company_id=? AND topic='one_liner'", (h["id"],))
        )
        shared = _words(text) & _words(theirs)
        if h["sector"] == f.company["sector"] and len(shared) >= 3:
            messages.append(
                f"Possible conflict with portfolio company {h['brand_name']} (shared: {', '.join(sorted(shared)[:4])}). Your call."
            )
    sectors = fact("mandate.sectors")
    sector = f.company["sector"]
    if sectors.known and sector and sector not in sectors.value:
        messages.append(f"Sector '{sector}' is not on the fund's list ({sectors.status.lower()} source). Your call.")
    return stop, messages, banners


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", text.lower())} - STOP


def _reasons(scores: list[Score], w: dict[str, float], gates: list[str], checks: list[Check]) -> list[str]:
    ranked = sorted(scores, key=lambda s: -w[s.dimension] * (abs(s.value - 3) if s.value else 1.5))
    out = gates[:1] + [f"{c.name}: fails. {c.detail}" for c in checks if not c.ok][:1]
    out += [f"{NAMES[s.dimension]} {'unknown' if s.value is None else f'{s.value}/5'}: {s.reason}" for s in ranked]
    return out[:3]


def _change(scores: list[Score], w: dict[str, float], stop: bool, gates: list[str]) -> str:
    if stop:
        return f"Only a change to the fund's exclusions. {gates[0]}"
    unknown = [s for s in scores if s.value is None]
    if unknown:
        s = max(unknown, key=lambda s: w[s.dimension])
        return f"Evidence on {NAMES[s.dimension].lower()}. {s.reason} It moves the score by up to {4 * w[s.dimension]:.1f} points."
    s = max(scores, key=lambda s: w[s.dimension] * (5 - (s.value or 0)))
    return f"Better evidence on {NAMES[s.dimension].lower()}, now {s.value}/5. {s.reason}"


ASK = {
    "team": "Why are you the right team, and which key role is still missing?",
    "market": "Who exactly buys this, how many of them are there, and what do they pay today?",
    "product": "What would stop a well-funded competitor copying this in 12 months?",
    "traction": "Can you share monthly revenue and retention by customer cohort for the last 18 months?",
    "economics": "What are gross margin and CAC payback by channel, with salaries included?",
    "fund_fit": "What are the round size, pre-money valuation and the space left for a lead investor?",
}


def questions(f: Facts, scores: list[Score], checks: list[Check]) -> list[str]:
    """The 5 questions that matter most: failed arithmetic, then unknowns, then risks, then weak scores."""
    w = scoring()["weights"]
    out = [f"Please walk us through this: {c.detail}" for c in checks if not c.ok]
    out += [ASK[s.dimension] for s in sorted((s for s in scores if s.value is None), key=lambda s: -w[s.dimension])]
    if (f.num("top_customer_share") or 0) >= 25:
        out.append(
            f"Your largest customer is {fmt(f.num('top_customer_share'), 'PCT')} of revenue. When does that contract renew, and what would losing it do?"
        )
    if f.num("churn") is None and "economics" in ASK:
        out.append("What is annual customer churn, by count and by value?")
    if "revenue" in f.by and f.by["revenue"]["status"] != "VERIFIED":
        out.append(
            f"Can you share filed accounts or GST returns that support {show(f.by['revenue'])} revenue for {f.by['revenue']['period']}?"
        )
    out += [
        ASK[s.dimension]
        for s in sorted((s for s in scores if s.value), key=lambda s: w[s.dimension] * ((s.value or 0) - 5))
    ]
    return list(dict.fromkeys(out))[:5]


def _warnings(con: sqlite3.Connection, company_id: int) -> list[str]:
    out: list[str] = []
    for d in repo.rows(con, "SELECT warnings_json FROM documents WHERE company_id = ?", (company_id,)):
        out += json.loads(d["warnings_json"])
    return list(dict.fromkeys(out))


def _save(con: sqlite3.Connection, f: Facts, s: Screen) -> None:
    config_hash = hashlib.sha256(json.dumps(scoring(), sort_keys=True).encode()).hexdigest()[:16]
    detail = json.dumps(
        {"scores": [asdict(x) for x in s.scores], "gates": s.gates, "banners": s.banners, "questions": s.questions}
    )
    with con:
        con.execute(
            "INSERT INTO screens(company_id,scores_json,score_low,score_high,recommendation,reasons_json,change_my_mind,"
            "config_hash,model_id,prompt_hash) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                s.company_id,
                detail,
                s.low,
                s.high,
                s.recommendation,
                json.dumps(s.reasons),
                s.change_my_mind,
                config_hash,
                RUBRIC_VERSION,
                "none",
            ),
        )
        if f.company["stage"] == "NEW":
            repo.update_company(con, s.company_id, stage="SCREENED")


def pass_reply(name: str, screen: Screen) -> str:
    """A short, respectful decline that gives one honest reason and no private detail."""
    weak = min((s for s in screen.scores if s.value), key=lambda s: s.value or 5, default=None)
    why = (
        "it falls outside what our fund can invest in"
        if screen.gates and screen.recommendation == "PASS" and "exclusion" in screen.gates[0]
        else (
            f"we could not get comfortable on {NAMES[weak.dimension].lower()} at this stage"
            if weak
            else "it is not the right fit for us now"
        )
    )
    return (
        f"Hi,\n\nThank you for sharing {name} with us. You have clearly put a lot into this, so I want to give you a direct answer: "
        f"we will not be taking it forward, because {why}.\n\nThis is one fund's view on limited information, and we have been wrong before. "
        "If things change materially, please write again.\n\nWishing you and the team well."
    )
