"""Minimal manifest validation for the BioFrame prototype."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


REQUIRED_TOP_LEVEL_KEYS = {
    "bioframe_version",
    "dataset_id",
    "dataset_version",
    "created_at",
    "logical_schema",
    "physical_layouts",
    "foreign_payloads",
    "source_maps",
    "provenance",
    "quality_gates",
}

REQUIRED_ENTITY_KEYS = {"entity_id", "entity_type", "dataset_id"}
REQUIRED_ASSAY_KEYS = {
    "assay_id",
    "assay_type",
    "platform",
    "target_entity_type",
    "feature_entity_type",
    "raw_unit",
}
REQUIRED_LAYOUT_KEYS = {
    "layout_id",
    "layout_type",
    "logical_inputs",
    "storage_refs",
    "valid_for_workloads",
}
REQUIRED_SOURCE_MAP_KEYS = {
    "source_format",
    "source_path",
    "bioframe_object_type",
    "bioframe_object_id",
    "transform_applied",
    "roundtrip_policy",
    "loss_policy",
}


@dataclass(frozen=True)
class Manifest:
    """A parsed BioFrame manifest."""

    data: dict[str, Any]

    @property
    def dataset_id(self) -> str:
        return str(self.data["dataset_id"])

    @property
    def dataset_version(self) -> str:
        return str(self.data["dataset_version"])

    @property
    def layout_ids(self) -> list[str]:
        return [str(layout["layout_id"]) for layout in self.data.get("physical_layouts", [])]


def validate_manifest(data: dict[str, Any]) -> Manifest:
    """Validate the minimal manifest contract and return a Manifest object."""

    errors: list[str] = []
    missing = REQUIRED_TOP_LEVEL_KEYS - set(data)
    if missing:
        errors.append(f"missing top-level keys: {sorted(missing)}")

    logical_schema = data.get("logical_schema")
    if not isinstance(logical_schema, dict):
        errors.append("logical_schema must be an object")
        logical_schema = {}

    entities = logical_schema.get("entities", [])
    assays = logical_schema.get("assays", [])
    relationships = logical_schema.get("relationships", [])

    if not isinstance(entities, list):
        errors.append("logical_schema.entities must be a list")
        entities = []
    if not isinstance(assays, list):
        errors.append("logical_schema.assays must be a list")
        assays = []
    if not isinstance(relationships, list):
        errors.append("logical_schema.relationships must be a list")

    _validate_records("entity", entities, REQUIRED_ENTITY_KEYS, errors)
    _validate_records("assay", assays, REQUIRED_ASSAY_KEYS, errors)
    _validate_records("physical_layout", data.get("physical_layouts", []), REQUIRED_LAYOUT_KEYS, errors)
    _validate_records("source_map", data.get("source_maps", []), REQUIRED_SOURCE_MAP_KEYS, errors)

    entity_ids = _collect_unique_ids("entity", entities, "entity_id", errors)
    _collect_unique_ids("assay", assays, "assay_id", errors)
    _collect_unique_ids("physical_layout", data.get("physical_layouts", []), "layout_id", errors)

    dataset_id = data.get("dataset_id")
    for entity in entities:
        if entity.get("dataset_id") != dataset_id:
            errors.append(
                f"entity {entity.get('entity_id')!r} dataset_id does not match manifest dataset_id"
            )

    for relationship in relationships if isinstance(relationships, list) else []:
        source = relationship.get("source_entity_id")
        target = relationship.get("target_entity_id")
        if source is not None and source not in entity_ids:
            errors.append(f"relationship source_entity_id {source!r} is not declared")
        if target is not None and target not in entity_ids:
            errors.append(f"relationship target_entity_id {target!r} is not declared")

    if errors:
        raise ValueError("\n".join(errors))

    return Manifest(data)


def _validate_records(
    name: str,
    records: Any,
    required_keys: set[str],
    errors: list[str],
) -> None:
    if not isinstance(records, list):
        errors.append(f"{name} records must be a list")
        return
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            errors.append(f"{name} record {index} must be an object")
            continue
        missing = required_keys - set(record)
        if missing:
            errors.append(f"{name} record {index} missing keys: {sorted(missing)}")


def _collect_unique_ids(
    name: str,
    records: Any,
    id_key: str,
    errors: list[str],
) -> set[str]:
    ids: set[str] = set()
    if not isinstance(records, list):
        return ids
    for index, record in enumerate(records):
        if not isinstance(record, dict) or id_key not in record:
            continue
        value = str(record[id_key])
        if value in ids:
            errors.append(f"duplicate {name} {id_key}: {value!r}")
        ids.add(value)
    return ids
