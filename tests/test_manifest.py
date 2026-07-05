import unittest

from bioframe.manifest import validate_manifest


def minimal_manifest():
    return {
        "bioframe_version": "0.1.0",
        "dataset_id": "ds",
        "dataset_version": "0.0.1",
        "created_at": "2026-06-16T00:00:00Z",
        "logical_schema": {
            "entities": [{"entity_id": "cell_1", "entity_type": "cell", "dataset_id": "ds"}],
            "assays": [
                {
                    "assay_id": "rna",
                    "assay_type": "rna",
                    "platform": "synthetic",
                    "target_entity_type": "cell",
                    "feature_entity_type": "feature",
                    "raw_unit": "count",
                }
            ],
            "relationships": [],
        },
        "physical_layouts": [
            {
                "layout_id": "rna_analysis",
                "layout_type": "analysis",
                "logical_inputs": ["rna"],
                "storage_refs": ["rna.zarr"],
                "valid_for_workloads": ["matrix_cell_slice"],
            }
        ],
        "foreign_payloads": [],
        "source_maps": [],
        "provenance": [],
        "quality_gates": {},
    }


class ManifestTest(unittest.TestCase):
    def test_validate_minimal_manifest(self):
        manifest = validate_manifest(minimal_manifest())

        self.assertEqual(manifest.dataset_id, "ds")
        self.assertEqual(manifest.layout_ids, ["rna_analysis"])

    def test_rejects_duplicate_entity_ids(self):
        data = minimal_manifest()
        data["logical_schema"]["entities"].append(
            {"entity_id": "cell_1", "entity_type": "cell", "dataset_id": "ds"}
        )

        with self.assertRaisesRegex(ValueError, "duplicate entity"):
            validate_manifest(data)

    def test_rejects_relationship_to_missing_entity(self):
        data = minimal_manifest()
        data["logical_schema"]["relationships"].append(
            {
                "source_entity_id": "cell_1",
                "target_entity_id": "missing",
                "relationship_type": "neighbor_of",
            }
        )

        with self.assertRaisesRegex(ValueError, "not declared"):
            validate_manifest(data)


if __name__ == "__main__":
    unittest.main()
