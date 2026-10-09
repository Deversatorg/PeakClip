/* Живой предпросмотр субтитров в окне клипа (план 2026-10-07, этап 4).

   Субтитры рисует libass, собранный в WebAssembly (пакет jassub), — тот же
   движок, что вшивает их в видео в ffmpeg. Текст .ass собирает сервер
   (GET /api/clips/subtitles) той же функцией, что и для прожига, поэтому то,
   что человек видит поверх клипа, совпадает с тем, что ляжет в файл: это
   проверено пробой на всех стилях (план, раздел «Проба»).

   Наложение одно на страницу: в окне показан один клип. Библиотека
   грузится лениво — при первом показе субтитров, а не с главной: в ней два
   мегабайта WebAssembly, и человеку, который клип только скачивает, они не
   нужны. Смена стиля — замена трека (setTrack), без пересоздания: проба
   намерила 1.5–7 мс на повторный выбор. */

let loader = null;

function loadJassub() {
  if (!loader) {
    loader = Promise.all([
      import('jassub'),
      import('jassub/dist/worker/worker.js?worker&url'),
      import('jassub/dist/wasm/jassub-worker.wasm?url'),
      import('jassub/dist/wasm/jassub-worker-modern.wasm?url'),
    ]).then(([lib, worker, wasm, modern]) => ({
      JASSUB: lib.default,
      workerUrl: worker.default,
      wasmUrl: wasm.default,
      modernWasmUrl: modern.default,
    }));
    // Не загрузилось (нет сети, старый браузер) — следующий показ попробует снова.
    loader.catch(() => { loader = null; });
  }
  return loader;
}

/* Ответы сервера по набору параметров. Стиль, выбранный второй раз, приходит
   из памяти страницы, а не из сети. */
const tracks = new Map();

export function subtitleTrack(params) {
  const query = new URLSearchParams(params).toString();
  if (!tracks.has(query)) {
    const request = fetch('/api/clips/subtitles?' + query)
      .then((response) => (response.ok ? response.json() : null))
      .catch(() => null);
    tracks.set(query, request);
    // Сбой сети не должен застрять в кэше навсегда.
    request.then((body) => { if (!body) tracks.delete(query); });
  }
  return tracks.get(query);
}

let current = null;   // { video, jassub, fonts: Set, customCanvas }
let latest = 0;       // номер последнего вызова: ответ на старый отбрасывается

async function repaint(entry) {
  const { video, jassub } = entry;
  if (!video.videoWidth) return;
  // На паузе кадр сам не перерисуется: новый стиль должен быть виден сразу.
  await jassub.manualRender({
    mediaTime: video.currentTime,
    width: video.videoWidth,
    height: video.videoHeight,
    expectedDisplayTime: performance.now(),
  }, true);
}

/* Показать субтитры поверх `video`. Параметры — запрос к серверу:
   { clip, style, target, position }. Ответ: 'shown', 'empty' (у клипа нет
   слов, которые можно показать), 'failed' (не загрузилось) или 'stale'
   (пока ждали, попросили другое). */
export async function showSubtitles(video, params, createCanvas = null) {
  const call = ++latest;
  let lib;
  let track;
  try {
    [lib, track] = await Promise.all([loadJassub(), subtitleTrack(params)]);
  } catch {
    if (call === latest) await hideSubtitles();
    return 'failed';
  }
  if (call !== latest) return 'stale';
  if (!track || !track.ass) {
    await dropCurrent();
    return track ? 'empty' : 'failed';
  }
  const fonts = (track.fonts || []).map((url) => new URL(url, location.href).href);
  if (current && (current.video !== video || current.customCanvas !== !!createCanvas)) {
    await dropCurrent();
  }
  let canvas = null;
  try {
    if (!current) {
      // В обычном режиме JASSUB вставляет свой холст рядом с video. Для
      // составного кадра ему нужен отдельный слой поверх холста вставки.
      canvas = createCanvas ? createCanvas() : null;
      const jassub = new lib.JASSUB({
        video,
        ...(canvas ? { canvas } : {}),
        subContent: track.ass,
        workerUrl: lib.workerUrl,
        wasmUrl: lib.wasmUrl,
        modernWasmUrl: lib.modernWasmUrl,
        fonts,
        // Без этого библиотека ищет шрифты в системе через Local Font Access,
        // и браузер спрашивает у человека разрешение. Нужные файлы и так
        // переданы — те же, что у прожига.
        queryFonts: false,
      });
      current = { video, jassub, fonts: new Set(fonts), customCanvas: !!createCanvas };
      await jassub.ready;
    } else {
      const missing = fonts.filter((url) => !current.fonts.has(url));
      if (missing.length) {
        await current.jassub.renderer.addFonts(missing);
        missing.forEach((url) => current.fonts.add(url));
      }
      await current.jassub.renderer.setTrack(track.ass);
    }
    if (call !== latest) return 'stale';
    await repaint(current);
    return 'shown';
  } catch {
    if (canvas && canvas.isConnected) canvas.remove();
    await dropCurrent();
    return 'failed';
  }
}

async function dropCurrent() {
  const entry = current;
  current = null;
  if (!entry) return;
  try {
    await entry.jassub.destroy();
  } catch {
    // Уже разрушено (например, вместе с карточкой) — убирать нечего.
  }
  if (entry.jassub._canvas && entry.jassub._canvas.isConnected) entry.jassub._canvas.remove();
}

/* Убрать субтитры. Ждавшие ответа вызовы ничего не покажут. */
export async function hideSubtitles() {
  latest += 1;
  await dropCurrent();
}

/* Показаны ли сейчас субтитры поверх этого плеера. */
export function subtitlesOn(video) {
  return !!current && current.video === video;
}
