"""Public pilot must never fetch or serve Deezer data, even via a direct URL."""
import sys
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "src"))

from api.routers import public  # noqa: E402


routes = (
    (public.music_trends_list, ()),
    (public.music_search, ("artist", None)),
    (public.music_peaks, ("123", None)),
    (public.music_full_track, ("123", None)),
    (public.music_full_audio, ("123",)),
    (public.music_track, ("123", None)),
)

with patch.object(public.settings, "music_trends", False), \
     patch.object(public.music_trends, "trends", side_effect=AssertionError("Deezer fetched")), \
     patch.object(public.music_trends, "search", side_effect=AssertionError("Deezer fetched")), \
     patch.object(public.music_full, "audio_path", side_effect=AssertionError("audio served")):
    for route, args in routes:
        try:
            route(*args)
        except HTTPException as exc:
            assert exc.status_code == 404, (route.__name__, exc.status_code)
        else:
            raise AssertionError(f"{route.__name__} stayed available in pilot")

print("pilot music routes disabled")
