"""Keeps the instructions, config and documents consistent with each other."""

import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
MD = [p for p in ROOT.rglob("*.md") if not {".venv", "node_modules", "demo-data"} & set(p.parts)]


def load(name):
    return yaml.safe_load((ROOT / "config" / name).read_text(encoding="utf-8"))


def test_claude_md_stays_short():
    assert len((ROOT / "CLAUDE.md").read_text(encoding="utf-8").splitlines()) < 200


def test_scoring_weights_and_example():
    cfg = load("scoring.yaml")
    w = cfg["weights"]
    assert sum(w.values()) == pytest.approx(1)
    assert set(w) == set(cfg["anchors"])
    known = {"team": 4, "market": 4, "product": 3, "economics": 3, "fund_fit": 4}
    base = sum(w[k] * v for k, v in known.items())
    assert base + w["traction"] * cfg["unknown_low"] == pytest.approx(3.15)
    assert base + w["traction"] * cfg["unknown_high"] == pytest.approx(3.95)


def test_fund_facts_carry_status():
    for section in load("fund.yaml").values():
        for name, item in section.items():
            assert item["status"] in {"CONFIRMED", "PUBLIC", "ASSUMPTION", "BLANK"}, name
            assert (item["value"] is None) == (item["status"] == "BLANK"), name
            assert item["status"] != "PUBLIC" or item.get("source"), name


def test_model_endpoint_is_local_and_never_cloud():
    cfg = load("models.yaml")
    assert cfg["endpoint"].startswith("http://127.0.0.1:")
    assert all("cloud" not in p["model"] for p in cfg["profiles"].values())


def test_returns_cases_balance():
    data = json.loads((ROOT / "tests/golden/returns_case_01.json").read_text(encoding="utf-8"))
    assert len(data["cases"]) == 14
    for case in data["cases"]:
        assert sum(case["payouts"].values()) == pytest.approx(case["exit_value"], abs=1e-4)


@pytest.mark.parametrize("path", MD, ids=lambda p: str(p.relative_to(ROOT)))
def test_referenced_files_exist(path):
    for ref in re.findall(
        r"`((?:docs|memory|config|schema|playbooks|tests|infra|\.claude)/[\w./-]+\.\w+)`",
        path.read_text(encoding="utf-8"),
    ):
        assert (ROOT / ref).exists(), f"{path.name} points to missing {ref}"


def test_only_the_gateway_can_reach_a_network():
    """Zone rule: no other module may import a network library, and nothing may send email."""
    network = re.compile(
        r"^\s*(?:import|from)\s+(httpx|requests|urllib\.request|socket|smtplib|aiohttp|http\.client)\b", re.M
    )
    for path in (ROOT / "src").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if path.parent.name != "llm":
            assert not network.search(text), path
        assert ".send(" not in text and "sendmail" not in text, path
