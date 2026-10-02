import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import local_mode; local_mode.enable()
import app
import subtitles as subs

def test_title_box_cache_and_probe():
    temp_dir = tempfile.gettempdir()
    title = "Тестовый заголовок для проверки кэша"
    canvas = (1080, 1920)

    # 1. First call (cold, measures and caches)
    t0 = time.perf_counter()
    box1 = app._measure_title_box(temp_dir, "tiktok_classic", {"plate": True, "size": 1.0}, title, canvas)
    t_cold = time.perf_counter() - t0
    assert box1 is not None, "Bounding box must not be None"
    assert len(box1) == 4

    # 2. Second call with exact same parameters (cache hit)
    t0 = time.perf_counter()
    box2 = app._measure_title_box(temp_dir, "tiktok_classic", {"plate": True, "size": 1.0}, title, canvas)
    t_hit = time.perf_counter() - t0
    assert box1 == box2, f"Cached box {box2} must match {box1}"
    assert t_hit < 0.01, f"Cache hit should be instant (<10ms), took {t_hit:.4f}s"

    # 3. Call with changed color/alpha/duration (should STILL hit cache because geometry is identical)
    t0 = time.perf_counter()
    box3 = app._measure_title_box(
        temp_dir, "tiktok_classic",
        {"plate": True, "size": 1.0, "colour": "#FF0000", "plate_alpha": 0.5, "duration": 4.0},
        title, canvas
    )
    t_hit2 = time.perf_counter() - t0
    assert box1 == box3, f"Box with different color must match: {box3} vs {box1}"
    assert t_hit2 < 0.01, f"Color change must hit cache (<10ms), took {t_hit2:.4f}s"

    # 4. Call with different font size scale (should re-measure and cache separately)
    box_larger = app._measure_title_box(temp_dir, "tiktok_classic", {"plate": True, "size": 1.4}, title, canvas)
    assert box_larger is not None
    assert box1 != box_larger, f"Different font size must produce different box ({box_larger} vs {box1})"
    height_orig = box1[3] - box1[1]
    height_larger = box_larger[3] - box_larger[1]
    assert height_larger > height_orig, f"Larger font must produce taller box due to size & wrapping ({height_larger} vs {height_orig})"

    print("Title box cache and probe tests PASSED successfully!")

if __name__ == "__main__":
    test_title_box_cache_and_probe()
