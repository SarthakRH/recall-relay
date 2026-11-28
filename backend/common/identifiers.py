"""Conservative identifier normalization (master guide §6.1, §6.6).

Only uppercasing and whitespace collapsing. Leading zeros, hyphens and punctuation
are meaningful and preserved. Values are never converted to numbers.
"""

import hashlib
import json


def normalize_identifier(value: str | None) -> str | None:
    if value is None:
        return None
    collapsed = " ".join(value.split()).upper()
    return collapsed or None


def canonical_sha256(data) -> str:
    """Stable SHA-256 of JSON-compatible data (sorted keys, no insignificant whitespace)."""
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
