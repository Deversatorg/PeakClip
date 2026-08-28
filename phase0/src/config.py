"""Central path configuration for Peakclip Phase 0.

Resolves all paths relative to this file's location, so scripts work
no matter what the current working directory is.
"""
import os
import shutil
import sys

# Force UTF-8 console output so Cyrillic/emoji stream titles never crash prints
# on a legacy Windows code page (cp1252/cp1251).
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SRC_DIR)  # the phase0 folder

BIN_DIR = os.path.join(BASE_DIR, "bin")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")


def _resolve_tool(name):
    """Locate an external tool both in local Windows dev (bundled .exe in
    bin/) and in a Linux container (installed on PATH via apt/pip)."""
    bundled = os.path.join(BIN_DIR, f"{name}.exe")
    if os.path.exists(bundled):
        return bundled
    found = shutil.which(name)
    if found:
        return found
    return bundled  # fall through so error messages show the expected path


FFMPEG = _resolve_tool("ffmpeg")
FFPROBE = _resolve_tool("ffprobe")
YT_DLP = _resolve_tool("yt-dlp")

# Make sure the output folder always exists before anyone writes to it.
os.makedirs(OUTPUT_DIR, exist_ok=True)
