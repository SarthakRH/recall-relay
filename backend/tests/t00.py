"""Shared access to the frozen T00 fixtures. Files are read, never modified."""

import json
from pathlib import Path

from django.conf import settings

REPO_ROOT = Path(settings.REPO_ROOT)
MANIFEST_PATH = REPO_ROOT / "evaluation/manifests/t00-fixtures.json"
NOTICE_PATH = REPO_ROOT / "evaluation/fixtures/public/cpsc-recall-25036.json"
CSV_PATH = REPO_ROOT / "evaluation/fixtures/synthetic/syn-heater-batch-001.csv"

# Explicit column mapping for the T00 synthetic batch (master guide §7.6: preview maps columns).
T00_MAPPING = {
    "external_id": "internal_sku",
    "sku": "internal_sku",
    "product_name": "product_name",
    "quantity": "quantity",
    "location": "location",
    "brand": "brand_on_record",
    "model": "label_model",
    "alternate_model": "supplier_invoice_model",
    "upc": "upc",
    "lot_code": "lot_code",
    "observed_at": "received_date",
}

# Manifest case type -> expected candidate kind under match-v1. SYN-005 is rejected at import preview.
EXPECTED_KIND = {
    "SYN-001": "exact",
    "SYN-002": "ambiguous",
    "SYN-003": "conflicting",
    "SYN-004": "missing_identifiers",
}


def manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def notice_record() -> dict:
    return json.loads(NOTICE_PATH.read_bytes().decode("utf-8"))[0]


def csv_bytes() -> bytes:
    return CSV_PATH.read_bytes()
