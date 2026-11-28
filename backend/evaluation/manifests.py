"""Validate evaluation manifests, fixture hashes and recall-family splits."""

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

PUBLIC_PREFIX = "evaluation/fixtures/public/"
RELEASE_SPLITS = {"held-out", "held_out", "release"}
ALLOWED_SPLITS = {"development", *RELEASE_SPLITS}
LEGACY_CASE_TYPES = {"exact", "ambiguous", "conflicting", "missing_identifiers", "duplicate"}
FIXTURE_ID = re.compile(r"\bPUB-CPSC-(\d+)\b")
FAMILY_ID = re.compile(r"^cpsc-(\d+)$")


class ManifestError(Exception):
    pass


class HashMismatch(ManifestError):
    pass


class SplitContamination(ManifestError):
    pass


class ReleaseSetRefused(ManifestError):
    pass


def load_manifests(root: Path) -> list[dict]:
    directory = root / "evaluation" / "manifests"
    paths = sorted(directory.glob("*.json"))
    if not paths:
        raise ManifestError("No evaluation manifests found.")
    loaded = []
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ManifestError(f"{path.name} is not JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ManifestError(f"{path.name} must be an object.")
        data = dict(data)
        data["_source"] = path.name
        loaded.append(data)
    validate_manifests(loaded, root)
    return loaded


def validate_manifests(manifests: list[dict], root: Path) -> None:
    by_token = validate_manifest_integrity(manifests, root)
    _refuse_uncredible_release(manifests, by_token)


def validate_manifest_integrity(manifests: list[dict], root: Path) -> dict[str, set[str]]:
    """Check inputs and split separation independently of release adjudication."""
    if not manifests:
        raise ManifestError("No evaluation manifests found.")
    seen_ids: set[str] = set()
    for manifest in manifests:
        _require_manifest_shape(manifest)
        for entry in _listed_files(manifest):
            fixture_id = entry["fixture_id"]
            if fixture_id in seen_ids:
                raise ManifestError(f"Duplicate fixture id {fixture_id}.")
            seen_ids.add(fixture_id)
            _check_hash(root, entry, required=entry["_required_hash"])
        _check_cases(manifest)

    by_token: dict[str, set[str]] = defaultdict(set)
    for manifest in manifests:
        for token in family_tokens(manifest, root):
            by_token[token].add(manifest["split"])
    leaks = {token: splits for token, splits in by_token.items() if len(splits) > 1}
    if leaks:
        shown = ", ".join(f"{token} in {sorted(splits)}" for token, splits in sorted(leaks.items()))
        raise SplitContamination(f"Related recall evidence leaks across splits: {shown}")
    return by_token


def family_tokens(manifest: dict, root: Path) -> set[str]:
    tokens: set[str] = set()
    if isinstance(manifest.get("recall_family"), str):
        tokens.update(_tokens_from_text(manifest["recall_family"]))
    for entry in manifest.get("public_fixtures") or []:
        tokens.add(f"fixture:{entry['fixture_id']}")
        tokens.add(f"recall:{entry['recall_number']}")
        raw = _resolved(root, entry["path"]).read_bytes()
        tokens.add("sha256:" + hashlib.sha256(raw).hexdigest().upper())
        tokens.update(_tokens_from_notice_bytes(raw))
        for value in _strings(entry):
            tokens.update(_tokens_from_text(value))
    for case in manifest.get("expected_cases") or []:
        for key in ("source_fixture", "recall_family", "expected_candidate"):
            value = case.get(key)
            if isinstance(value, str):
                tokens.update(_tokens_from_text(value))
        for related in case.get("related_families") or []:
            tokens.update(_tokens_from_text(str(related)))
    return tokens


def file_digest(root: Path, relative: str) -> tuple[str, int]:
    raw = _resolved(root, relative).read_bytes()
    return hashlib.sha256(raw).hexdigest().upper(), len(raw)


def _refuse_uncredible_release(manifests: list[dict], by_token: dict[str, set[str]]) -> None:
    release = [manifest for manifest in manifests if manifest["split"] in RELEASE_SPLITS]
    if not release:
        return
    recalls = {token.split(":", 1)[1] for token in by_token if token.startswith("recall:")}
    reasons = []
    if len(recalls) < 2:
        reasons.append(f"only {len(recalls)} public recall family is present")
    if any(not manifest.get("domain_reviewer_adjudicated") for manifest in release):
        reasons.append("labels are not domain-reviewer adjudicated")
    for manifest in release:
        for entry in manifest.get("public_fixtures") or []:
            if not str(entry["path"]).startswith(PUBLIC_PREFIX):
                reasons.append("release evidence must be an unmodified public fixture")
    if reasons:
        raise ReleaseSetRefused(
            "Refusing a held-out or release split: "
            + "; ".join(reasons)
            + ". Variants of one recall family are not a credible held-out release set."
        )


def _require_manifest_shape(manifest: dict) -> None:
    for key in ("manifest_version", "split", "labeler"):
        if key not in manifest:
            raise ManifestError(f"Manifest {manifest.get('_source', '')} is missing {key}.")
    if manifest["split"] not in ALLOWED_SPLITS:
        raise ManifestError(f"Unknown split {manifest['split']!r}.")
    if not isinstance(manifest["labeler"], str) or not manifest["labeler"].strip():
        raise ManifestError("Manifest labeler is required.")
    lists = ("public_fixtures", "synthetic_fixtures", "adversarial_fixtures", "rejected_fixtures")
    if not any(manifest.get(name) for name in lists):
        raise ManifestError(f"Manifest {manifest.get('_source', '')} has no fixtures.")


def _listed_files(manifest: dict) -> list[dict]:
    listed = []
    for name, required, origin_marker in (
        ("public_fixtures", True, "PUBLIC"),
        ("synthetic_fixtures", True, "SYNTHETIC"),
        ("adversarial_fixtures", True, "SYNTHETIC"),
        ("rejected_fixtures", True, "SYNTHETIC"),
    ):
        for entry in manifest.get(name) or []:
            if not isinstance(entry, dict):
                raise ManifestError(f"{name} entries must be objects.")
            for key in ("fixture_id", "path", "origin"):
                if not entry.get(key):
                    raise ManifestError(f"{name} entry is missing {key}.")
            if origin_marker not in entry["origin"]:
                raise ManifestError(f"{entry['fixture_id']} origin must contain {origin_marker}.")
            if name == "public_fixtures" and not entry.get("recall_number"):
                raise ManifestError(f"{entry['fixture_id']} is missing recall_number.")
            if name == "rejected_fixtures" and entry.get("expected_outcome") != "rejected":
                raise ManifestError(f"{entry['fixture_id']} must expect outcome rejected.")
            copied = dict(entry)
            copied["_required_hash"] = required
            listed.append(copied)
    return listed


def _check_cases(manifest: dict) -> None:
    cases = manifest.get("expected_cases") or []
    if not isinstance(cases, list):
        raise ManifestError("expected_cases must be a list.")
    seen: set[str] = set()
    inventory_ids = {
        entry["fixture_id"]
        for name in ("synthetic_fixtures", "adversarial_fixtures")
        for entry in manifest.get(name) or []
    }
    for case in cases:
        row_ref = case.get("row_ref")
        if not row_ref or row_ref in seen:
            raise ManifestError(f"Duplicate or missing row_ref {row_ref!r}.")
        seen.add(row_ref)
        if case.get("clearance_permitted"):
            raise ManifestError(f"{row_ref} cannot permit clearance.")
        if "expected_kind" not in case:
            if case.get("case_type") not in LEGACY_CASE_TYPES:
                raise ManifestError(f"{row_ref} has no explicit matcher expectation.")
            continue
        _check_explicit_expectation(case, inventory_ids)


def _check_explicit_expectation(case: dict, inventory_ids: set[str]) -> None:
    row_ref = case["row_ref"]
    kind = case["expected_kind"]
    inventory_fixture = case.get("inventory_fixture")
    if inventory_ids and inventory_fixture not in inventory_ids:
        raise ManifestError(f"{row_ref} does not name an inventory fixture in this manifest.")
    if kind is None:
        if case.get("expects_candidate") or not case.get("abstention_is_expected_success"):
            raise ManifestError(f"{row_ref} abstains without an explicit expected abstention.")
        if case.get("unknown_is_expected_success"):
            raise ManifestError(f"{row_ref} cannot count abstention as unknown success.")
        return
    if not case.get("expects_candidate") or case.get("abstention_is_expected_success"):
        raise ManifestError(f"{row_ref} expectation disagrees with expected_kind {kind!r}.")
    unknown = bool(case.get("unknown_is_expected_success"))
    if unknown != (kind == "missing_identifiers"):
        raise ManifestError("Unknown counts as success only when missing_identifiers is the expected kind.")


def _check_hash(root: Path, entry: dict, *, required: bool) -> None:
    digest, size = file_digest(root, entry["path"])
    declared = entry.get("sha256")
    declared_size = entry.get("bytes")
    if declared is None and declared_size is None:
        if required:
            raise ManifestError(f"{entry['fixture_id']} is missing sha256 and bytes.")
        return
    if str(declared).upper() != digest or declared_size != size:
        raise HashMismatch(
            f"{entry['path']} hash or size does not match the manifest (got {digest}, {size} bytes)."
        )


def _resolved(root: Path, relative: str) -> Path:
    parts = Path(relative).parts
    if not relative or Path(relative).is_absolute() or ".." in parts:
        raise ManifestError(f"Fixture path escapes the repository: {relative}")
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ManifestError(f"Fixture path escapes the repository: {relative}")
    if not path.is_file():
        raise ManifestError(f"Missing fixture file {relative}.")
    return path


def _tokens_from_notice_bytes(raw: bytes) -> set[str]:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return set()
    records = payload if isinstance(payload, list) else [payload]
    tokens = set()
    for record in records:
        number = record.get("RecallNumber") if isinstance(record, dict) else None
        if number:
            tokens.add(f"recall:{number}")
    return tokens


def _tokens_from_text(value: str) -> set[str]:
    tokens = {f"fixture:{match.group(0)}" for match in FIXTURE_ID.finditer(value)}
    tokens.update(f"recall:{match.group(1)}" for match in FIXTURE_ID.finditer(value))
    family = FAMILY_ID.fullmatch(value.strip())
    if family:
        tokens.add(f"recall:{family.group(1)}")
    for match in re.finditer(r"RecallNumber=(\d+)", value):
        tokens.add(f"recall:{match.group(1)}")
    return tokens


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        found = []
        for item in value.values():
            found.extend(_strings(item))
        return found
    if isinstance(value, list):
        found = []
        for item in value:
            found.extend(_strings(item))
        return found
    return []
