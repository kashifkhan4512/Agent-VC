"""Loads YAML config. Every fund fact keeps its status, so outputs can label assumptions."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = ROOT / "config"
RULES_FILE = "fund-rules.json"
STATUSES = {"CONFIRMED", "PUBLIC", "ASSUMPTION", "BLANK"}


@dataclass(frozen=True)
class Fact:
    """A fund fact with its provenance."""

    value: Any
    status: str
    source: str = ""

    @property
    def known(self) -> bool:
        return self.value is not None


def demo_mode() -> bool:
    return os.environ.get("VC_MODE", "demo").lower() != "live"


def set_mode(live: bool) -> None:
    """Switch between the demo and the investor's own workspace while the app is running."""
    os.environ["VC_MODE"] = "live" if live else "demo"


def data_dir() -> Path:
    """Demo data stays in the project. Live data stays outside it, away from the coding agent."""
    default = ROOT / "demo-data" if demo_mode() else Path.home() / "vc-data"
    path = Path(os.environ.get("VC_DATA_DIR", str(default))).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read(name: str) -> dict[str, Any]:
    return yaml.safe_load((CONFIG_DIR / name).read_text(encoding="utf-8")) or {}


@lru_cache(maxsize=2)
def _facts(demo: bool) -> dict[str, Fact]:
    facts: dict[str, Fact] = {}
    raw = {f"{section}.{key}": item for section, items in _read("fund.yaml").items() for key, item in items.items()}
    if demo:
        raw |= _read("demo.yaml").get("overrides", {})
    for key, item in raw.items():
        if item.get("status") not in STATUSES:
            raise ValueError(f"config: {key} has no valid status")
        facts[key] = Fact(item.get("value"), item["status"], item.get("source") or item.get("ask", ""))
    return facts


def save_rules(person: str, target_pct: float | None, hurdle: float | None, exclusions: list[str]) -> None:
    """Keep the fund rules the investor typed in Settings next to their data. Blank answers stay unknown."""
    if not person.strip():
        raise ValueError("enter your name")
    if target_pct is not None and not 0 < target_pct <= 100:
        raise ValueError("the ownership target must be between 0 and 100")
    if hurdle is not None and not 1 <= hurdle <= 100:
        raise ValueError("the lowest return must be between 1 and 100 times the money")
    values = {
        "mandate.target_ownership_pct": target_pct,
        "fund.return_hurdle_moic": hurdle,
        "mandate.hard_exclusions": exclusions or None,
    }
    source = f"Entered in Settings by {person.strip()[:60]} on {date.today().isoformat()}"
    kept = {k: {"value": v, "source": source} for k, v in values.items() if v is not None}
    (data_dir() / RULES_FILE).write_text(json.dumps(kept, indent=1), encoding="utf-8")


def _typed_rules() -> dict[str, Fact]:
    path = data_dir() / RULES_FILE
    if demo_mode() or not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {k: Fact(x["value"], "CONFIRMED", x["source"]) for k, x in raw.items()}


def fact(key: str) -> Fact:
    """Return a fund fact. Unknown keys are BLANK rather than an error, so callers must handle them."""
    return all_facts().get(key, Fact(None, "BLANK", "Not in config/fund.yaml"))


def all_facts() -> dict[str, Fact]:
    return _facts(demo_mode()) | _typed_rules()


@lru_cache(maxsize=1)
def scoring() -> dict[str, Any]:
    cfg = _read("scoring.yaml")
    if abs(sum(cfg["weights"].values()) - 1) > 1e-9:
        raise ValueError("config: scoring weights must sum to 1")
    return cfg


@lru_cache(maxsize=1)
def models() -> dict[str, Any]:
    return _read("models.yaml")
