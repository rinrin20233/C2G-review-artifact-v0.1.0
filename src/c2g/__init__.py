"""Anonymous Authors prototype package."""

from c2g.dataset import Dataset, open_dataset
from c2g.manifest import Manifest, validate_manifest

__version__ = "0.1.1"

open = open_dataset

__all__ = ["Dataset", "Manifest", "__version__", "open", "open_dataset", "validate_manifest"]
