import json
import random
from pathlib import Path

import pytest

from vc_agent.finance.deal_model import irr
from vc_agent.finance.waterfall import Preferred, waterfall

GOLD = json.loads((Path(__file__).parent / "golden/returns_case_01.json").read_text(encoding="utf-8"))
CLASSES = [Preferred(p["name"], p["invested"], p["ownership"], p["order"]) for p in GOLD["preferred"]]


@pytest.mark.parametrize("case", GOLD["cases"], ids=lambda c: f"{c['seniority']}-{c['exit_value']:.0f}")
def test_reference_cases(case):
    pay = waterfall(case["exit_value"], CLASSES, GOLD["common_ownership"], case["seniority"] == "stacked")
    assert pay == pytest.approx(case["payouts"], abs=1e-4)


def test_properties_on_random_cap_tables():
    rng = random.Random(7)  # noqa: S311
    for _ in range(400):
        weights = [rng.random() for _ in range(5)]
        owns = [w / sum(weights) for w in weights]
        classes = [Preferred(str(i), rng.uniform(1, 60), owns[i], i) for i in range(4)]
        stacked, last = rng.random() < 0.5, dict.fromkeys("0123", 0.0)
        for value in sorted(rng.uniform(0, 900) for _ in range(25)):
            pay = waterfall(value, classes, owns[4], stacked)
            assert sum(pay.values()) == pytest.approx(value)
            assert min(pay.values()) >= -1e-9
            for name, before in last.items():
                assert pay[name] >= before - 1e-6  # a higher exit never pays a class less
                last[name] = pay[name]


def test_irr():
    assert irr([-100, 0, 121]) == pytest.approx(0.10)
    assert irr([-100, 0, 0]) is None


def test_bad_ownership_is_refused():
    with pytest.raises(ValueError, match="sum to 1"):
        waterfall(10, [Preferred("A", 1, 0.5, 1)], 0.2)
