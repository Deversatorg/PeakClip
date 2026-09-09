"""Разметка «кто говорит» в браузере, а не в блокноте.

Заготовку делает label_speakers.py: границы фраз берутся из распознавания речи,
и от человека нужно одно — сказать, КТО произнёс каждую фразу. Раньше это
делалось правкой JSON вручную, с картинкой людей в соседнем окне. На сорока
фразах это невыносимо, а размечать надо десятки клипов — без разметки ступень
кадрирования по говорящему не проверяема (см. план, пункт B1).

Здесь то же самое, но: клип играет ровно ту фразу, которую размечаете; люди
показаны миниатюрами лиц; ответ — одна клавиша; список сам едет дальше; каждый
ответ сразу пишется на диск. Ничего не надо сохранять и никуда переключаться.

    py bench/label_ui.py                       # клипы эталона
    py bench/label_ui.py "output/Стрим_123/clip_4.mp4"   # и свои тоже

Дальше открыть напечатанный адрес. Считает результат bench/score_speakers.py.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8")

import config  # noqa: F401 - UTF-8 вывод
import framing as F
import vertical as V
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from label_speakers import build_worksheet

CLIPS_DIR = os.path.join(HERE, "vertical")
THUMBS = os.path.join(tempfile.gettempdir(), "peakclip_label_thumbs")
PORT = int(os.environ.get("PEAKCLIP_LABEL_PORT", "8421"))

app = FastAPI(title="Peakclip labelling")

# Клип -> путь к файлу. Заполняется при старте: эталон плюс то, что передали
# в командной строке.
_clips = {}


def _register(clip_path):
    name = os.path.splitext(os.path.basename(clip_path))[0]
    _clips[name] = os.path.abspath(clip_path)
    return name


def _json_path(name):
    clip = _clips[name]
    return os.path.join(os.path.dirname(clip), f"{name}.speakers.json")


def _load(name):
    path = _json_path(name)
    if not os.path.exists(path):
        raise HTTPException(404, f"Нет заготовки для {name} — сделайте её кнопкой на главной")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save(name, data):
    with open(_json_path(name), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _progress(name):
    """(размечено, всего) или None, если заготовки ещё нет."""
    path = _json_path(name)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    phrases = data.get("фразы", [])
    return sum(1 for p in phrases if p.get("person") is not None), len(phrases)


def _thumb(name, person):
    """Миниатюра лица человека. Считается один раз и кладётся во временную папку.

    Не рядом с клипом: там лежит результат прогона, и служебные картинки в нём
    человек потом не отличит от своих (та же причина, по которой тестовые
    рендеры уехали из output).
    """
    os.makedirs(THUMBS, exist_ok=True)
    out = os.path.join(THUMBS, f"{name}_{person}.jpg")
    if os.path.exists(out):
        return out

    data = _load(name)
    people = {p["номер"]: p for p in data["люди"]}
    if person not in people:
        raise HTTPException(404, "нет такого человека")
    clip = _clips[name]
    geom = V.probe_geometry(clip)
    centre = people[person]["x_в_кадре"]
    width = max(220, geom.src_w // 6)
    x0 = int(max(0, min(centre - width / 2, geom.src_w - width)))
    subprocess.run(
        [config.FFMPEG, "-v", "error", "-y", "-ss", f"{geom.duration / 2:.2f}",
         "-i", clip, "-frames:v", "1",
         "-vf", f"crop={int(width)}:{geom.src_h}:{x0}:0,scale=220:-2", out],
        check=False)
    if not os.path.exists(out):
        raise HTTPException(500, "не удалось вырезать миниатюру")
    return out


@app.get("/api/clips")
def api_clips():
    rows = []
    for name in sorted(_clips):
        done = _progress(name)
        rows.append({"name": name,
                     "labelled": None if done is None else done[0],
                     "total": None if done is None else done[1]})
    return rows


@app.post("/api/clips/{name}/worksheet")
def api_make_worksheet(name: str):
    if name not in _clips:
        raise HTTPException(404, "нет такого клипа")
    print(f"Готовлю заготовку для {name} (распознавание речи, это небыстро)...")
    out = build_worksheet(_clips[name])
    if not out:
        raise HTTPException(422, "в клипе меньше двух людей или нет речи — размечать нечего")
    return {"ok": True}


@app.get("/api/clips/{name}")
def api_clip(name: str):
    if name not in _clips:
        raise HTTPException(404, "нет такого клипа")
    data = _load(name)
    return {"clip": data["clip"],
            "people": data["люди"],
            "phrases": data["фразы"]}


@app.post("/api/clips/{name}/phrase/{index}")
async def api_set_person(name: str, index: int, request: Request):
    if name not in _clips:
        raise HTTPException(404, "нет такого клипа")
    body = await request.json()
    person = body.get("person")
    data = _load(name)
    if not 0 <= index < len(data["фразы"]):
        raise HTTPException(404, "нет такой фразы")
    data["фразы"][index]["person"] = person
    _save(name, data)
    done = sum(1 for p in data["фразы"] if p.get("person") is not None)
    return {"ok": True, "labelled": done, "total": len(data["фразы"])}


@app.get("/thumb/{name}/{person}.jpg")
def thumb(name: str, person: int):
    if name not in _clips:
        raise HTTPException(404, "нет такого клипа")
    return FileResponse(_thumb(name, person), media_type="image/jpeg")


@app.get("/video/{name}.mp4")
def video(name: str, request: Request):
    """Отдаёт клип с поддержкой Range.

    Без Range браузер не умеет перематывать: он тянет файл с начала и играет
    подряд. Для разметки это смертельно — весь смысл в том, чтобы прыгать на
    нужную фразу.
    """
    if name not in _clips:
        raise HTTPException(404, "нет такого клипа")
    path = _clips[name]
    size = os.path.getsize(path)
    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(path, media_type="video/mp4")

    units, _, spec = range_header.partition("=")
    if units.strip() != "bytes":
        return FileResponse(path, media_type="video/mp4")
    start_s, _, end_s = spec.partition("-")
    start = int(start_s) if start_s.strip() else 0
    end = int(end_s) if end_s.strip() else size - 1
    start = max(0, min(start, size - 1))
    end = max(start, min(end, size - 1))
    with open(path, "rb") as f:
        f.seek(start)
        chunk = f.read(end - start + 1)
    return Response(chunk, status_code=206, media_type="video/mp4",
                    headers={"Content-Range": f"bytes {start}-{end}/{size}",
                             "Accept-Ranges": "bytes",
                             "Content-Length": str(len(chunk))})


@app.get("/", response_class=HTMLResponse)
def index():
    return HTMLResponse(PAGE)


PAGE = """
<!doctype html><html lang="ru"><head><meta charset="utf-8">
<title>Разметка «кто говорит»</title>
<style>
 :root { --bg:#0e0f11; --panel:#17191d; --line:#262a30; --text:#e8eaed;
         --dim:#9aa0a6; --accent:#d8ff3e; }
 * { box-sizing:border-box; }
 body { margin:0; background:var(--bg); color:var(--text); font:15px/1.45
        system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; }
 header { padding:12px 18px; border-bottom:1px solid var(--line); display:flex;
          gap:16px; align-items:center; flex-wrap:wrap; }
 select, button { background:var(--panel); color:var(--text);
          border:1px solid var(--line); border-radius:8px; padding:7px 12px;
          font:inherit; cursor:pointer; }
 button:hover { border-color:var(--accent); }
 .bar { flex:1; height:8px; background:var(--panel); border-radius:99px;
        overflow:hidden; min-width:120px; }
 .bar i { display:block; height:100%; background:var(--accent); width:0; }
 main { display:grid; grid-template-columns:minmax(380px,44%) 1fr; gap:18px;
        padding:18px; align-items:start; }
 video { width:100%; border-radius:12px; background:#000; }
 .people { display:flex; gap:10px; flex-wrap:wrap; margin-top:14px; }
 .person { background:var(--panel); border:2px solid var(--line);
           border-radius:12px; padding:6px; cursor:pointer; text-align:center;
           width:104px; }
 .person img { width:90px; height:120px; object-fit:cover; border-radius:8px;
               display:block; }
 .person b { display:block; margin-top:5px; font-size:13px; }
 .person:hover { border-color:var(--accent); }
 .list { max-height:calc(100vh - 120px); overflow:auto; border:1px solid
         var(--line); border-radius:12px; }
 .row { display:grid; grid-template-columns:78px 1fr 96px; gap:10px;
        padding:10px 12px; border-bottom:1px solid var(--line); cursor:pointer; }
 .row:hover { background:#1b1e23; }
 .row.on { background:#20242b; box-shadow:inset 3px 0 0 var(--accent); }
 .t { color:var(--dim); font-variant-numeric:tabular-nums; font-size:13px; }
 .who { text-align:right; font-size:13px; color:var(--dim); }
 .who.set { color:var(--accent); font-weight:600; }
 .hint { color:var(--dim); font-size:13px; padding:10px 18px 0; }
 kbd { background:var(--panel); border:1px solid var(--line); border-radius:5px;
       padding:1px 6px; font:12px ui-monospace,monospace; }
</style></head><body>
<header>
  <select id="clip"></select>
  <button id="make" hidden>Сделать заготовку</button>
  <button id="makeall">Сделать все</button>
  <span id="work" class="t"></span>
  <div class="bar"><i id="fill"></i></div>
  <span id="count" class="t"></span>
</header>
<div class="hint">
  <kbd>1</kbd>…<kbd>9</kbd> — кто говорит · <kbd>0</kbd> — неясно или хором ·
  <kbd>Space</kbd> — переиграть фразу · <kbd>↑</kbd><kbd>↓</kbd> — соседняя фраза.
  Ответ сохраняется сразу.
</div>
<main>
  <div>
    <video id="v" controls preload="metadata"></video>
    <div class="people" id="people"></div>
  </div>
  <div class="list" id="list"></div>
</main>
<script>
const $ = s => document.querySelector(s);
let name = null, data = null, cur = 0, stopAt = null;

const fmt = s => `${Math.floor(s/60)}:${String(Math.floor(s%60)).padStart(2,'0')}`;

async function loadClips() {
  const rows = await (await fetch('/api/clips')).json();
  $('#clip').innerHTML = rows.map(r => {
    const p = r.total === null ? 'нет заготовки' : `${r.labelled}/${r.total}`;
    return `<option value="${r.name}">${r.name} — ${p}</option>`;
  }).join('');
  // Список перечитывается после каждой заготовки, и выбор обязан пережить это:
  // иначе цикл «сделать все» на каждом шаге перебрасывал бы человека на первый
  // клип.
  if (name && rows.some(r => r.name === name)) $('#clip').value = name;
  else if (rows.length) select(rows[0].name);
}

async function select(n) {
  name = n; $('#clip').value = n;
  // Видео ставится ВСЕГДА и первым делом. Раньше при отсутствии заготовки
  // функция выходила раньше этой строки, и в плеере оставался предыдущий клип —
  // выглядело так, будто видео вообще не грузится.
  $('#v').src = '/video/' + encodeURIComponent(n) + '.mp4';
  const res = await fetch('/api/clips/' + encodeURIComponent(n));
  if (res.status === 404) {           // заготовки ещё нет
    data = null; stopAt = null;
    $('#make').hidden = false;
    $('#fill').style.width = '0';     // иначе полоса остаётся от прошлого клипа
    $('#count').textContent = 'заготовки нет';
    $('#list').innerHTML =
      '<div class="hint" style="padding:18px">Для этого клипа ещё нет разбивки на фразы.<br><br>' +
      'Нажмите <b>«Сделать заготовку»</b> — распознавание речи разобьёт клип на фразы ' +
      'и найдёт людей. Это занимает примерно минуту на каждые полминуты клипа.<br><br>' +
      'Кнопка <b>«Сделать все»</b> сделает то же самое для всех клипов подряд — ' +
      'можно запустить и заняться другим.</div>';
    $('#people').innerHTML = ''; return;
  }
  $('#make').hidden = true;
  data = await res.json();
  $('#people').innerHTML = data.people.map((p, i) =>
    `<div class="person" onclick="assign(${p.номер})">
       <img src="/thumb/${encodeURIComponent(n)}/${p.номер}.jpg" alt="">
       <b>${i + 1} · человек ${p.номер}</b></div>`).join('') +
    `<div class="person" onclick="assign(null)" style="display:flex;
       align-items:center;justify-content:center;height:138px">
       <b>0 · неясно</b></div>`;
  draw(); go(0);
}

function draw() {
  $('#list').innerHTML = data.phrases.map((p, i) => `
    <div class="row ${i === cur ? 'on' : ''}" onclick="go(${i})">
      <span class="t">${fmt(p.start)}</span>
      <span>${p.текст || '<i style="color:#6b7076">без текста</i>'}</span>
      <span class="who ${p.person !== null ? 'set' : ''}">${
        p.person !== null ? 'человек ' + p.person : '—'}</span>
    </div>`).join('');
  const done = data.phrases.filter(p => p.person !== null).length;
  $('#fill').style.width = (100 * done / data.phrases.length) + '%';
  $('#count').textContent = `${done} из ${data.phrases.length}`;
  const on = $('.row.on'); if (on) on.scrollIntoView({block:'nearest'});
}

function go(i) {
  if (!data || i < 0 || i >= data.phrases.length) return;
  cur = i; draw(); play();
}

function play() {
  const p = data.phrases[cur], v = $('#v');
  v.currentTime = Math.max(0, p.start - 0.3);
  stopAt = p.end + 0.3;
  v.play().catch(() => {});
}

$('#v').addEventListener('timeupdate', () => {
  if (stopAt !== null && $('#v').currentTime >= stopAt) { $('#v').pause(); stopAt = null; }
});

async function assign(person) {
  if (!data) return;
  data.phrases[cur].person = person;
  draw();
  await fetch(`/api/clips/${encodeURIComponent(name)}/phrase/${cur}`,
    {method:'POST', headers:{'Content-Type':'application/json'},
     body: JSON.stringify({person})});
  if (cur + 1 < data.phrases.length) go(cur + 1);   // сам едет дальше
}

document.addEventListener('keydown', e => {
  if (!data || e.target.tagName === 'SELECT') return;
  if (e.key >= '1' && e.key <= '9') {
    const p = data.people[+e.key - 1];
    if (p) { assign(p.номер); e.preventDefault(); }
  } else if (e.key === '0') { assign(null); e.preventDefault(); }
  else if (e.key === 'ArrowDown') { go(cur + 1); e.preventDefault(); }
  else if (e.key === 'ArrowUp') { go(cur - 1); e.preventDefault(); }
  else if (e.key === ' ') { play(); e.preventDefault(); }
});

$('#clip').addEventListener('change', e => select(e.target.value));

// Заготовка делается минуту и больше, поэтому кнопка обязана показывать, что
// работа идёт, и сколько уже. Без этого нажатие выглядит как «ничего не
// произошло», и человек жмёт ещё раз.
async function makeOne(target) {
  const started = Date.now();
  const tick = setInterval(() => {
    $('#work').textContent = `${target}: распознаю речь… ${
      Math.round((Date.now() - started) / 1000)} с`;
  }, 500);
  try {
    const r = await fetch(`/api/clips/${encodeURIComponent(target)}/worksheet`,
                          {method:'POST'});
    if (!r.ok) {
      const why = (await r.json().catch(() => ({}))).detail || 'не получилось';
      $('#work').textContent = `${target}: ${why}`;
      return false;
    }
    return true;
  } finally { clearInterval(tick); }
}

$('#make').addEventListener('click', async () => {
  $('#make').disabled = true;
  const ok = await makeOne(name);
  $('#make').disabled = false;
  await loadClips();
  if (ok) { $('#work').textContent = ''; select(name); }
});

$('#makeall').addEventListener('click', async () => {
  $('#makeall').disabled = true;
  const rows = await (await fetch('/api/clips')).json();
  const todo = rows.filter(r => r.total === null).map(r => r.name);
  for (const n of todo) { await makeOne(n); await loadClips(); }
  $('#makeall').disabled = false;
  $('#work').textContent = todo.length ? 'готово' : 'заготовки уже у всех';
  select(name);
});

loadClips();
</script></body></html>
"""


def main():
    args = sys.argv[1:]
    if args and args[0] == "--dialogue":
        # Список, отобранный bench/find_dialogue.py: только клипы, где людей
        # двое и больше. Размечать «кто говорит» имеет смысл именно там — в
        # геймплее и на дороге отвечать на этот вопрос не о ком, и эталон из
        # таких клипов ничего не проверяет.
        path = args[1] if len(args) > 1 else os.path.join(ROOT, "output", "dialogue_clips.json")
        with open(path, encoding="utf-8") as f:
            rows = json.load(f)
        for row in rows:
            if os.path.exists(row["clip"]):
                _register(row["clip"])
        print(f"Клипов с разговором: {len(_clips)} (из {os.path.basename(path)})")
    elif args:
        for a in args:
            if os.path.isdir(a):
                # Папку прогона удобнее передать целиком, чем перечислять клипы.
                # Вертикальные версии пропускаются: размечать надо ИСХОДНЫЙ
                # горизонтальный кадр, по нему и считается, кто попал в окно.
                found = sorted(n for n in os.listdir(a)
                               if n.endswith(".mp4") and "_vertical" not in n)
                for n in found:
                    _register(os.path.join(a, n))
                print(f"{a}: клипов {len(found)}")
            elif os.path.exists(a):
                _register(a)
            else:
                print(f"нет файла: {a}")
    else:
        for n in sorted(os.listdir(CLIPS_DIR)):
            if n.endswith(".mp4"):
                _register(os.path.join(CLIPS_DIR, n))

    if not _clips:
        print("Нечего размечать: не нашлось ни одного клипа.")
        return 1

    ready = sum(1 for n in _clips if _progress(n) is not None)
    print(f"Клипов: {len(_clips)} (с готовой заготовкой: {ready})")
    print(f"Разметка: http://localhost:{PORT}")
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
