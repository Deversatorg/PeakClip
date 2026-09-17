"""Один безопасный FFmpeg-фильтр для ручек цветокоррекции."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
for path in (ROOT, SRC):
    if path not in sys.path:
        sys.path.insert(0, path)

import encoder


neutral = encoder.normalize_color_grade()
assert neutral == encoder.COLOR_GRADE_DEFAULTS
assert encoder.color_grade_filter(neutral) == "", "нейтральные ручки не требуют фильтра"

tuned = encoder.color_grade_filter({
    "brightness": 0.12,
    "contrast": 1.35,
    "saturation": 1.4,
    "gamma": 0.9,
})
assert tuned == "eq=brightness=0.120:contrast=1.350:saturation=1.400:gamma=0.900"

clamped = encoder.normalize_color_grade({
    "brightness": 9,
    "contrast": -2,
    "saturation": 20,
    "gamma": "сломано",
})
assert clamped["brightness"] == encoder.COLOR_GRADE_BOUNDS["brightness"][1]
assert clamped["contrast"] == encoder.COLOR_GRADE_BOUNDS["contrast"][0]
assert clamped["saturation"] == encoder.COLOR_GRADE_BOUNDS["saturation"][1]
assert clamped["gamma"] == encoder.COLOR_GRADE_DEFAULTS["gamma"]

print("color grade tests: OK")
