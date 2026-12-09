"""What of a tool's request and output may be shown to a person.

A copy of business-backend's src/services/redaction.py: both run the corpus in
contracts/redaction-v1.json, so they cannot drift apart unnoticed. The worker cleans before the
details leave it; the backend cleans again on write.
"""

import re
from collections.abc import Iterable

MAX_ARGUMENTS = 2048
MAX_OUTPUT = 4096
# Looked at before cleaning, so that a huge output costs a bounded amount of work.
_SCAN = MAX_OUTPUT * 8
_MIN_SECRET = 6
MASK = "[redacted]"

_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL
)
_AUTHORIZATION = re.compile(r"(?i)\b(authorization\s*[:=]\s*)(?:(?:bearer|basic|token)\s+)?[^\s'\"]+")
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}")
_URL_CREDENTIALS = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/@:]+:[^\s/@]+@")
_NAMED = re.compile(
    r"(?i)(?P<name>[\"']?[A-Za-z0-9_.-]*(?:key|token|secret|passw(?:or)?d|passwd|pwd|credential)[A-Za-z0-9_.-]*[\"']?)"
    r"(?P<sep>\s*[=:]\s*)(?P<value>\[redacted\]|\"[^\"]*\"|'[^']*'|[^\s&,;)}\]]+)"
)
_SHAPES = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}(?:\.[A-Za-z0-9_-]*)?)"
)
# Names that merely contain a sensitive word ("monkey", "keyboard") are not secrets.
_NOT_NAMES = re.compile(r"(?i)^[\"']?(?:monkey|keyboard|donkey|turkey|hockey|jockey|keynote|keyword)[\"']?$")


def _named(match: re.Match[str]) -> str:
    name = match.group("name")
    if _NOT_NAMES.match(name) or not re.search(
        r"(?i)(?:^|[^a-z])(?:[a-z0-9]*_)?(?:api)?(?:key|token|secret|passw(?:or)?d|passwd|pwd|credential)", name
    ):
        return match.group(0)
    return f"{name}{match.group('sep')}{MASK}"


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    """The text without credentials, and without the values of the secrets the caller knows."""
    cleaned = _PRIVATE_KEY.sub(MASK, text)
    for secret in sorted({value for value in secrets if len(value) >= _MIN_SECRET}, key=len, reverse=True):
        cleaned = cleaned.replace(secret, MASK)
    cleaned = _AUTHORIZATION.sub(lambda match: f"{match.group(1)}{MASK}", cleaned)
    cleaned = _BEARER.sub(f"Bearer {MASK}", cleaned)
    cleaned = _URL_CREDENTIALS.sub(lambda match: f"{match.group(1)}{MASK}@", cleaned)
    cleaned = _SHAPES.sub(MASK, cleaned)
    return _NAMED.sub(_named, cleaned)


def bound(text: str, limit: int, secrets: Iterable[str] = ()) -> tuple[str, bool]:
    """The cleaned text cut to the limit, and whether it was cut. Cleaning comes first, so a
    secret that straddles the limit is gone before the cut."""
    scanned = text[:_SCAN]
    cleaned = redact(scanned, secrets)
    cut = len(text) > _SCAN or len(cleaned) > limit
    return (cleaned[:limit] if cut else cleaned), cut
