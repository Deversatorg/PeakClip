"""The YuNet face model ships with the repository.

It used to be a manual download: an image built from a clean clone silently
lacked face framing while /api/ready stayed green (audit 2026-11-16). The file
is committed now; this check keeps it present and identical to the sum
recorded in requirements-cv.txt.

    py tests/test_face_model.py
"""
import hashlib
import os
import re
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for path in (APP, os.path.join(APP, "src")):
    if path not in sys.path:
        sys.path.insert(0, path)

import framing  # noqa: E402

with open(os.path.join(APP, "requirements-cv.txt"), encoding="utf-8") as handle:
    recorded = re.search(r"sha256 ([0-9a-f]{64})", handle.read())
assert recorded, "requirements-cv.txt lost the YuNet sha256 line"

model = framing.face_model_path()
assert model, "bin/models/face_detection_yunet_2023mar.onnx is missing"
with open(model, "rb") as handle:
    actual = hashlib.sha256(handle.read()).hexdigest()
assert actual == recorded.group(1), f"YuNet model differs: {actual}"

print("face model: committed YuNet file matches its recorded sha256")
