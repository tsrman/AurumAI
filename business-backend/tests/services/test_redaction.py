"""What a person may see of a tool's request and output: no secrets, and bounded."""

import json
from pathlib import Path

import pytest

from src.services.redaction import MAX_ARGUMENTS, MAX_OUTPUT, bound, redact

# The corpus writes its fake credentials with a "\u00a6" inside, so that the release audit does not
# take them for real ones; it is removed here.
CORPUS = json.loads(
    (Path(__file__).parents[3] / "contracts/redaction-v1.json").read_text().replace("\u00a6", "")
)


@pytest.mark.parametrize("case", CORPUS["cases"], ids=lambda case: case["name"])
def test_corpus(case: dict) -> None:
    cleaned = redact(case["text"], case["secrets"])
    for secret in case["absent"]:
        assert secret not in cleaned
    for kept in case["present"]:
        assert kept in cleaned


def test_a_secret_cut_by_the_bound_is_not_left_half_visible() -> None:
    secret = "zq9Xw7Lp2Rm4Vb8N"
    text = "x" * (MAX_OUTPUT - 8) + secret + " tail"
    text_out, cut = bound(text, MAX_OUTPUT, [secret])
    assert cut is True
    assert "zq9X" not in text_out
    assert len(text_out) <= MAX_OUTPUT


def test_bound_reports_whether_it_cut() -> None:
    assert bound("short", MAX_ARGUMENTS, []) == ("short", False)
    cleaned, cut = bound("y" * (MAX_ARGUMENTS + 50), MAX_ARGUMENTS, [])
    assert cut is True and len(cleaned) == MAX_ARGUMENTS


def test_a_very_long_input_is_handled_without_scanning_all_of_it() -> None:
    cleaned, cut = bound("a=b " * 2_000_000, MAX_OUTPUT, [])
    assert cut is True and len(cleaned) <= MAX_OUTPUT


def test_short_values_are_not_treated_as_secrets() -> None:
    # A one-character "secret" would blank the text.
    assert redact("a b c", ["a", ""]) == "a b c"
