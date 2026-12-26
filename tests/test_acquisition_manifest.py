import json
from dataclasses import FrozenInstanceError, replace

import pytest

from sonaris.acquisition_manifest import AcquisitionEntry, approved_entry, load_manifest
from sonaris.domain import Permissions, RightsRecord


@pytest.fixture
def entry_data():
    return {
        "url": "https://example.invalid/numeric.wav",
        "rights_id": "rights",
        "owner_id": "owner",
        "source_id": "source",
        "license_identifier": "license",
        "evidence_ref": "private-review",
        "attribution": "attribution",
        "title": "title",
        "artist": "artist",
    }


@pytest.fixture
def rights():
    return RightsRecord(
        rights_id="rights", owner_id="owner", source_id="source",
        license_identifier="license", evidence="private-review", verified=True,
        permissions=Permissions(catalogue_storage=True, catalogue_analysis=True,
                                recommendation_visibility=True, model_training=False),
    )


def save(tmp_path, data):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_load_entries_and_immutable_values(tmp_path, entry_data):
    other = {**entry_data, "rights_id": "other", "sha256": "a" * 64}
    entries = load_manifest(save(tmp_path, [entry_data, other]))
    assert entries == [AcquisitionEntry(**entry_data), AcquisitionEntry(**other)]
    with pytest.raises(FrozenInstanceError):
        entries[0].title = "changed"


@pytest.mark.parametrize("data", [[], {}, None, [None], ["entry"]])
def test_reject_invalid_root_or_entry(tmp_path, data):
    with pytest.raises(ValueError):
        load_manifest(save(tmp_path, data))


@pytest.mark.parametrize("field", [
    "url", "rights_id", "owner_id", "source_id", "license_identifier", "evidence_ref",
    "attribution", "title", "artist",
])
def test_reject_missing_field(tmp_path, entry_data, field):
    del entry_data[field]
    with pytest.raises(ValueError):
        load_manifest(save(tmp_path, [entry_data]))


@pytest.mark.parametrize("value", [None, 42, False, "", " \t\n", [], {}])
def test_reject_invalid_field_values(tmp_path, entry_data, value):
    entry_data["title"] = value
    with pytest.raises(ValueError):
        load_manifest(save(tmp_path, [entry_data]))


@pytest.mark.parametrize("digest", [None, "", "A" * 64, "g" * 64, "a" * 63, "a" * 65])
def test_reject_invalid_digest(tmp_path, entry_data, digest):
    entry_data["sha256"] = digest
    with pytest.raises(ValueError):
        load_manifest(save(tmp_path, [entry_data]))


def test_reject_unknown_fields_and_duplicate_entries(tmp_path, entry_data):
    with pytest.raises(ValueError):
        load_manifest(save(tmp_path, [{**entry_data, "unknown": "value"}]))
    with pytest.raises(ValueError):
        load_manifest(save(tmp_path, [entry_data, {**entry_data, "title": "different"}]))


def test_reject_duplicate_json_keys(tmp_path):
    path = tmp_path / "manifest.json"
    path.write_text('[{"url": "one", "url": "two"}]', encoding="utf-8")
    with pytest.raises(ValueError):
        load_manifest(path)


def test_malformed_json(tmp_path):
    path = tmp_path / "manifest.json"
    path.write_text("[", encoding="utf-8")
    with pytest.raises(ValueError):
        load_manifest(path)


def test_approved_without_training_permission(entry_data, rights):
    assert approved_entry(AcquisitionEntry(**entry_data), rights) is None


@pytest.mark.parametrize("change", [
    {"verified": False}, {"rights_id": "other"}, {"owner_id": "other"},
    {"source_id": "other"}, {"license_identifier": "other"}, {"evidence": "other"},
])
def test_reject_unverified_or_mismatched_rights(entry_data, rights, change):
    with pytest.raises(PermissionError):
        approved_entry(AcquisitionEntry(**entry_data), replace(rights, **change))


def test_reject_unknown_rights(entry_data):
    with pytest.raises(PermissionError):
        approved_entry(AcquisitionEntry(**entry_data), None)


@pytest.mark.parametrize("permission", [
    "catalogue_storage", "catalogue_analysis", "recommendation_visibility",
])
def test_reject_missing_catalogue_permission(entry_data, rights, permission):
    permissions = replace(rights.permissions, **{permission: False})
    with pytest.raises(PermissionError):
        approved_entry(AcquisitionEntry(**entry_data), replace(rights, permissions=permissions))


def test_digest_matching_and_optional(entry_data, rights):
    entry = AcquisitionEntry(**entry_data, sha256="a" * 64)
    approved_entry(entry, replace(rights, approved_sha256="a" * 64))
    approved_entry(entry, rights)
    approved_entry(AcquisitionEntry(**entry_data), replace(rights, approved_sha256="b" * 64))
    with pytest.raises(ValueError):
        approved_entry(entry, replace(rights, approved_sha256="b" * 64))
