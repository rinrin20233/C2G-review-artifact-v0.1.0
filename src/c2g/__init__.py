"""Anonymous Authors prototype package."""

from c2g.dataset import Dataset, open_dataset
from c2g.manifest import Manifest, validate_manifest

open = open_dataset

__all__ = ["Dataset", "Manifest", "open", "open_dataset", "validate_manifest"]
