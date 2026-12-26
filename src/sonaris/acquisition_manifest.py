"""Parse private curator manifests and validate their reviewed rights."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .domain import RightsRecord


@dataclass(frozen=True)
class AcquisitionEntry:
    url: str
    rights_id: str
    owner_id: str
    source_id: str
    license_identifier: str
    evidence_ref: str
    attribution: str
    title: str
    artist: str
    sha256: str | None = None


_REQUIRED = frozenset({
    "url", "rights_id", "owner_id", "source_id", "license_identifier",
    "evidence_ref", "attribution", "title", "artist",
})


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result


def load_manifest(path: Path) -> list[AcquisitionEntry]:
    """Load a nonempty, strictly shaped JSON array without accessing the network."""
    with path.open(encoding="utf-8") as file:
        data = json.load(file, object_pairs_hook=_unique_object)
    if not isinstance(data, list) or not data:
        raise ValueError("Manifest must be a nonempty JSON array")

    entries = []
    seen = set()
    for item in data:
        if not isinstance(item, dict) or not _REQUIRED <= item.keys() or item.keys() - (
            _REQUIRED | {"sha256"}
        ):
            raise ValueError("Invalid manifest entry fields")
        if any(not isinstance(value, str) or not value.strip() for value in item.values()):
            raise ValueError("Manifest entry values must be nonblank strings")
        if "sha256" in item and not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]):
            raise ValueError("Invalid manifest SHA-256")
        entry = AcquisitionEntry(**item)
        key = (entry.url, entry.rights_id)
        if key in seen:
            raise ValueError("Duplicate manifest entry")
        seen.add(key)
        entries.append(entry)
    return entries


def approved_entry(entry: AcquisitionEntry, rights: RightsRecord | None) -> None:
    """Require an independently reviewed, matching catalogue authorization.

    Callers must recheck the current rights after downloading and verify any
    approved digest against the downloaded bytes.
    """
    if rights is None or not rights.verified:
        raise PermissionError("Rights are absent or unverified")
    if (
        rights.rights_id != entry.rights_id
        or rights.owner_id != entry.owner_id
        or rights.source_id != entry.source_id
        or rights.license_identifier != entry.license_identifier
        or rights.evidence != entry.evidence_ref
    ):
        raise PermissionError("Rights do not match manifest entry")
    permissions = rights.permissions
    if not (
        permissions.catalogue_storage
        and permissions.catalogue_analysis
        and permissions.recommendation_visibility
    ):
        raise PermissionError("Rights do not permit catalogue acquisition")
    if rights.approved_sha256 and entry.sha256 and rights.approved_sha256 != entry.sha256:
        raise ValueError("Approved and manifest SHA-256 values differ")
