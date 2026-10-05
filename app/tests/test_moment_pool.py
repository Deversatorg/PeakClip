"""Пул моментов прогона: откуда дорезка и замена берут новые клипы
(план управления клипами, этап 4).

Без сети и без базы: анализаторы подменены. Проверяется то, что решает,
какой клип человек получит следующим: что занято, в каком порядке предлагать,
когда расширять пул и как не прислать тот же момент второй раз.

    py tests/test_moment_pool.py
"""
import os
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows
from jobs import moment_pool as mp  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


def raises(name, code, fn):
    try:
        fn()
    except mp.PoolError as exc:
        check(name, exc.code, code)
        return
    check(name, "без ошибки", code)


def twitch(cid, start, rank):
    return {"candidate_id": cid, "clip_start": start, "clip_end": start + 30,
            "event_seconds": start + 10, "rank_score": rank, "time": f"0:{start // 60:02d}:00"}


def youtube(cid, event, score):
    return {"candidate_id": cid, "clip_start": event - 6, "clip_end": event + 39,
            "event_seconds": event, "z": 1.0, "replay": {"score": score}, "mode": "highlights"}


print("что занято")
pool = [twitch("a", 100, 50), twitch("b", 400, 40), twitch("c", 800, 30),
        twitch("d", 1200, 20), twitch("e", 1600, 10)]
result = {"candidates": pool, "clips": [{"candidate_id": "a"}], "rejected": ["b"]}
check("свободны все, кроме клипа набора, отвергнутого и занятого",
      [c["candidate_id"] for c in mp.remaining(result, busy=["c"])], ["d", "e"])

print()
print("порядок — по силе, а не по месту в списке")
# Так прогон YouTube без умного отбора сохраняет пул: по времени, не по силе.
yt = [youtube("v-0", 100, 0.2), youtube("v-1", 300, 0.9), youtube("v-2", 600, 0.5)]
check("YouTube: сначала сильнейший по карте перемоток",
      [c["candidate_id"] for c in mp.remaining({"candidates": yt})], ["v-1", "v-2", "v-0"])
check("Twitch: по рангу всплеска",
      [c["candidate_id"] for c in mp.remaining({"candidates": pool[::-1]})],
      ["a", "b", "c", "d", "e"])
seq = [{"candidate_id": f"s{n}", "part_number": n, "mode": "sequential",
        "clip_start": n * 60, "clip_end": n * 60 + 60} for n in (3, 1, 2)]
check("«подряд»: по номеру части",
      [c["candidate_id"] for c in mp.remaining({"candidates": seq})], ["s1", "s2", "s3"])

print()
print("выбор")
chosen, added = mp.pick(result, busy=["c"])
check("авто — сильнейший свободный, пул не расширяется", (chosen["candidate_id"], added), ("d", []))
chosen, _ = mp.pick(result, candidate_id="e")
check("ручной — именно выбранный", chosen["candidate_id"], "e")
raises("ручной выбор занятого — отказ", "moment_unavailable",
       lambda: mp.pick(result, candidate_id="a"))
raises("ручной выбор отвергнутого — отказ", "moment_unavailable",
       lambda: mp.pick(result, candidate_id="b"))

print()
print("расширение — один раз и только когда свободных нет")
calls = []


def widen_once():
    calls.append(1)
    return [twitch("f", 2000, 5)]


full = {"candidates": pool, "clips": [{"candidate_id": c["candidate_id"]} for c in pool]}
chosen, added = mp.pick(full, widen_fn=widen_once)
check("пустой остаток — пул расширен, выбран новый момент",
      (chosen["candidate_id"], [c["candidate_id"] for c in added], len(calls)), ("f", ["f"], 1))
calls.clear()
mp.pick(result, widen_fn=widen_once)
check("есть свободные — расширения нет", len(calls), 0)
raises("и после расширения пусто — «моментов больше нет»", "pool_exhausted",
       lambda: mp.pick(full, widen_fn=lambda: []))

print()
print("новые моменты не повторяют известные")
known = [twitch("a", 100, 50)]
check("тот же идентификатор отсеян", mp.fresh([twitch("a", 100, 50)], known), [])
check("пик сдвинулся на секунды — новый id, но тот же момент — отсеян",
      mp.fresh([twitch("a2", 104, 49)], known), [])
check("другой момент проходит, а повтор внутри находок — нет",
      [c["candidate_id"] for c in mp.fresh([twitch("x", 900, 1), twitch("y", 905, 1)], known)],
      ["x"])

print()
print("расширение Twitch — пересчёт с бо́льшим пулом во временной папке")
seen = {}


def fake_twitch(url, **kw):
    seen.update(kw)
    os.makedirs(kw["output_dir"], exist_ok=True)
    return pool + [twitch("g", 2500, 4), twitch("h", 2600, 3)]


new = mp.widen({"candidates": pool}, {"refine": False, "ignore_start": 60}, "u", "twitch", "123",
               twitch_scan=fake_twitch)
check("пул вдвое больше прежнего", seen["top_k"], 10)
check("параметры прогона сохранены", (seen["refine"], seen["ignore_start"]), (False, 60))
check("в пул идут только новые, с пометкой «слабее»",
      [(c["candidate_id"], c["widened"]) for c in new], [("g", True), ("h", True)])
check("рабочая папка анализатора убрана", os.path.exists(seen["output_dir"]), False)

print()
print("расширение YouTube — свои номера, а не порядковые пересчёта")


def fake_youtube(url, **kw):
    seen["yt"] = kw
    # Пересчёт нумерует заново: его «номер 0» — уже не тот момент.
    return [youtube("v-0", 300, 0.9), youtube("v-0", 1500, 0.4), youtube("v-1", 2100, 0.3)]


new = mp.widen({"candidates": yt}, {"max_duration": 45}, "u", "youtube", "VID",
               youtube_scan=fake_youtube)
check("известный момент отсеян, новые получили новые номера",
      [(c["candidate_id"], c["event_seconds"]) for c in new],
      [("VID-yt-w1", 1500), ("VID-yt-w2", 2100)])
check("пул по силе, а график не рисуется", (seen["yt"]["pool_size"], seen["yt"]["output_dir"]),
      (8, None))

print()
print("«подряд» — продолжение с конца последней части")
parts = [{"candidate_id": "p1", "part_number": 1, "mode": "sequential", "clip_start": 100,
          "clip_end": 190}, {"candidate_id": "p2", "part_number": 2, "mode": "sequential",
                             "clip_start": 190, "clip_end": 280}]
clips = [{"candidate_id": "p2", "clip_version": {"render_window": {"start": 190, "end": 284.5}}}]
new = mp.widen({"candidates": parts, "clips": clips},
               {"mode": "sequential", "top": 2, "max_duration": 90}, "u", "youtube", "VID",
               duration=600)
check("первая новая часть начинается там, где кончился нарезанный клип",
      new[0]["clip_start"], 284.5)
check("нумерация частей продолжается", [c["part_number"] for c in new][:2], [3, 4])
check("части не выходят за конец записи", new[-1]["clip_end"] <= 600, True)
check("конец записи — продолжать нечего",
      mp.widen({"candidates": parts, "clips": clips}, {"mode": "sequential", "top": 2,
               "max_duration": 90}, "u", "youtube", "VID", duration=285), [])

print()
print("момент для панели выбора")
public = mp.public_moment({**twitch("a", 100, 50), "widened": True,
                           "chat_messages": [{"text": f"m{i}"} for i in range(9)],
                           "timing_trace": {"points": [1, 2, 3]}})
check("только нужное: время, сила, пять сообщений чата, пометка",
      (public["strength"], public["chat"], public["widened"], "timing_trace" in public),
      (50.0, ["m0", "m1", "m2", "m3", "m4"], True, False))

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
