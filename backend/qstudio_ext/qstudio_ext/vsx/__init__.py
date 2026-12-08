"""VS Code extension support: manifests, VSIX handling, Open VSX, compatibility, dependencies, store, host supervisor."""

from .compat import SUPPORTED_API, analyze
from .manifest import STUDIO_CATEGORIES, ManifestError, VsxManifest, parse_manifest
from .store import VsxError, VsxStore
from .vsix import VsixError, inspect_vsix

__all__ = ["SUPPORTED_API", "STUDIO_CATEGORIES", "ManifestError", "VsxError", "VsxManifest", "VsxStore", "VsixError",
           "analyze", "inspect_vsix", "parse_manifest"]
