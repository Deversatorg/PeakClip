"""Resolve a requested output file without crossing a run's directory."""
import os

from config import OUTPUT_DIR


def output_file(relative, expected_folder=None):
    """Return a canonical path inside output (and optionally one run), or None.

    Decode URL paths before calling this helper. Reject traversal components
    before normalization, and resolve symlinks before checking the boundary.
    """
    parts = str(relative or "").replace("\\", "/").split("/")
    if not parts or any(part in ("", ".", "..") for part in parts):
        return None
    if expected_folder is not None and parts[0] != str(expected_folder):
        return None
    root = os.path.realpath(OUTPUT_DIR)
    target = os.path.realpath(os.path.join(root, *parts))
    scope = (os.path.realpath(os.path.join(root, str(expected_folder)))
             if expected_folder is not None else root)
    try:
        if os.path.commonpath((root, scope, target)) != root:
            return None
        if expected_folder is not None and os.path.commonpath((scope, target)) != scope:
            return None
    except ValueError:  # Windows paths on different drives
        return None
    return target
