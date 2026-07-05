"""Anonymous Authors prototype package."""

from bioframe.dataset import Dataset, open_dataset
from bioframe.manifest import Manifest, validate_manifest

open = open_dataset

__all__ = ["Dataset", "Manifest", "open", "open_dataset", "validate_manifest"]
