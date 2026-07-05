"""Interop planning primitives.

This module defines dependency-light contracts for lossless import planning. Real
format readers such as h5ad, SpatialData, and Seurat should lower their source
objects into these structures before writing BioFrame manifests and layouts.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


LOSS_POLICIES = {
    "lossless",
    "foreign_payload_preserved",
    "unsupported_blocked",
    "lossy_explicit",
}


@dataclass(frozen=True)
class SourceMapEntry:
    """Mapping from a source-format path to a BioFrame object."""

    source_format: str
    source_path: str
    bioframe_object_type: str
    bioframe_object_id: str
    transform_applied: str
    roundtrip_policy: str
    loss_policy: str

    def to_dict(self) -> dict[str, str]:
        if self.loss_policy not in LOSS_POLICIES:
            raise ValueError(f"unknown loss policy: {self.loss_policy}")
        return asdict(self)


@dataclass(frozen=True)
class ForeignPayload:
    """A preserved source object BioFrame cannot yet semantically promote."""

    payload_id: str
    source_format: str
    source_path: str
    storage_ref: str
    roundtrip_policy: str
    checksum: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        return asdict(self)


@dataclass(frozen=True)
class InteropPlan:
    """A lossless import plan for one source artifact."""

    source_format: str
    source_ref: str
    manifest_patch: dict[str, Any]
    source_map: tuple[SourceMapEntry, ...] = field(default_factory=tuple)
    foreign_payloads: tuple[ForeignPayload, ...] = field(default_factory=tuple)
    blocked_reasons: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_blocked(self) -> bool:
        return bool(self.blocked_reasons)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_format": self.source_format,
            "source_ref": self.source_ref,
            "manifest_patch": self.manifest_patch,
            "source_map": [entry.to_dict() for entry in self.source_map],
            "foreign_payloads": [payload.to_dict() for payload in self.foreign_payloads],
            "blocked_reasons": list(self.blocked_reasons),
        }


def manifest_from_interop_plan(
    plan: InteropPlan,
    *,
    dataset_id: str,
    dataset_version: str,
    created_at: str,
) -> dict[str, Any]:
    """Build a minimal BioFrame manifest from a non-blocked interop plan."""

    if plan.is_blocked:
        raise ValueError("cannot build a manifest from a blocked interop plan")

    patch = plan.manifest_patch
    logical_schema = patch.get("logical_schema", {})
    return {
        "bioframe_version": "0.1.0",
        "dataset_id": dataset_id,
        "dataset_version": dataset_version,
        "created_at": created_at,
        "logical_schema": {
            "entities": list(logical_schema.get("entities", [])),
            "assays": list(logical_schema.get("assays", [])),
            "relationships": list(logical_schema.get("relationships", [])),
        },
        "physical_layouts": list(patch.get("physical_layouts", [])),
        "foreign_payloads": [payload.to_dict() for payload in plan.foreign_payloads],
        "source_maps": [entry.to_dict() for entry in plan.source_map],
        "provenance": [
            {
                "operation_id": "import_source",
                "operation_type": "interop_import_plan",
                "source_format": plan.source_format,
                "source_ref": plan.source_ref,
                "provenance_level": "P0",
            }
        ],
        "quality_gates": {
            "lossless_interop_required": True,
            "source_format": plan.source_format,
        },
    }
