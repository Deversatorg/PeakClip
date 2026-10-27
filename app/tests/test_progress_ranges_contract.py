"""Диапазоны полосы на странице совпадают с прогрессом сервера.

После намеренной правки диапазонов обновить эталон командой:
    python tests/test_progress_ranges_contract.py --write
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app" / "src"))
import progress  # noqa: E402

FIXTURE = ROOT / "frontend" / "test" / "fixtures" / "progress-ranges.json"
ranges = {stage: list(bounds) for stage, bounds in progress._STAGE_RANGES.items()}

if sys.argv[1:] == ["--write"]:
    FIXTURE.write_text(json.dumps(ranges, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {FIXTURE}")
else:
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert ranges == expected, "Диапазоны прогресса изменились; проверьте фронтенд и обновите эталон"
    print(f"Matched {len(ranges)} server progress ranges")
