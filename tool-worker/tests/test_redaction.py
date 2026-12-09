"""The worker's copy of the redaction, against the corpus shared with business-backend."""

import json
from pathlib import Path

import pytest

from src.redaction import MAX_OUTPUT, bound, redact

CORPUS = json.loads((Path(__file__).parents[2] / "contracts/redaction-v1.json").read_text())


@pytest.mark.parametrize("case", CORPUS["cases"], ids=lambda case: case["name"])
def test_corpus(case: dict) -> None:
    cleaned = redact(case["text"], case["secrets"])
    for secret in case["absent"]:
        assert secret not in cleaned
    for kept in case["present"]:
        assert kept in cleaned


def test_a_secret_cut_by_the_bound_is_not_left_half_visible() -> None:
    secret = "zq9Xw7Lp2Rm4Vb8N"
    cleaned, cut = bound("x" * (MAX_OUTPUT - 8) + secret + " tail", MAX_OUTPUT, [secret])
    assert cut is True and "zq9X" not in cleaned and len(cleaned) <= MAX_OUTPUT
