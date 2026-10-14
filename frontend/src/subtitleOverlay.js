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

function clearSubtitleTracks() {
  tracks.clear();
  // An account transition also invalidates a subtitle request already in
  // flight and removes any captions rendered for the previous session.
  hideSubtitles();
}

if (typeof window !== 'undefined') {
  window.addEventListener('peakclip:account', clearSubtitleTracks);
}

export function subtitleTrack(params) {
  const query = new URLSearchParams(params).toString();
  if (!tracks.has(query)) {
    const request = fetch('/api/clips/subtitles?' + query)
      .then((response) => (response.ok ? response.json() : null))
      .catch(() => null);
    tracks.set(query, request);
    // Сбой сети не должен застрять в кэше навсегда.
    request.then((body) => {
      if (!body && tracks.get(query) === request) tracks.delete(query);
    });
  }
  return tracks.get(query);
}

let current = null;   // { video, jassub, fonts: Set, customCanvas }
let latest = 0;       // номер последнего вызова: ответ на старый отбрасывается
let fallback = null;  // { video, box, image, params, controller, objectUrl, ... }

function stopFallback() {
  const entry = fallback;
  fallback = null;
  if (!entry) return;
  entry.generation += 1;
  entry.controller?.abort();
  if (entry.seekTimer) clearTimeout(entry.seekTimer);
  entry.video.removeEventListener('play', entry.onPlay);
  entry.video.removeEventListener('pause', entry.onPaused);
  entry.video.removeEventListener('seeked', entry.onPaused);
  if (entry.objectUrl) URL.revokeObjectURL(entry.objectUrl);
  entry.image.remove();
}

function fallbackUrl(params, time) {
  const query = new URLSearchParams({ ...params, t: String(time) });
  return '/api/clips/subtitles/frame?' + query.toString();
}

async function refreshFallback(entry) {
  if (fallback !== entry || !entry.video.paused) return;
  const time = entry.video.currentTime || 0;
  const frameTime = Math.round(time * 4) / 4;
  if (entry.requestedTime === frameTime && entry.image.dataset.ready === '1') {
    entry.image.hidden = false;
    return;
  }
  if (entry.requestedTime === frameTime && entry.pending) return entry.pending;
  entry.requestedTime = frameTime;
  entry.image.dataset.ready = '0';
  entry.image.hidden = true;
  const generation = ++entry.generation;
  entry.controller?.abort();
  const controller = new AbortController();
  entry.controller = controller;
  const request = (async () => {
    try {
      const response = await fetch(fallbackUrl(entry.params, time), { signal: controller.signal });
      if (!response.ok) throw new Error('Subtitle frame request failed');
      const blob = await response.blob();
      if (fallback !== entry || generation !== entry.generation || !entry.video.paused) return;
      const objectUrl = URL.createObjectURL(blob);
      if (entry.objectUrl) URL.revokeObjectURL(entry.objectUrl);
      entry.objectUrl = objectUrl;
      entry.image.src = objectUrl;
      entry.image.dataset.ready = '1';
      entry.image.hidden = false;
      entry.onError?.(false);
    } catch (error) {
      if (error.name === 'AbortError' || fallback !== entry || generation !== entry.generation) return;
      entry.image.hidden = true;
      entry.onError?.(true);
    }
  })();
  entry.pending = request;
  try {
    await request;
  } finally {
    if (entry.pending === request) entry.pending = null;
  }
}

/* Static rendered fallback for browsers where JASSUB cannot initialize.
   Requests happen only while paused; play hides the last frame immediately. */
export function showSubtitleFallback(video, params, box, onError = null) {
  stopFallback();
  if (!video || !box) return Promise.resolve('failed');
  const image = document.createElement('img');
  image.className = 'clip__subtitle-fallback';
  image.alt = '';
  image.setAttribute('aria-hidden', 'true');
  image.hidden = true;
  box.insertBefore(image, box.querySelector('.clip__title-overlay'));
  const entry = {
    video, box, image, params, onError, controller: null, objectUrl: null,
    requestedTime: null, generation: 0, pending: null, seekTimer: null,
  };
  entry.onPlay = () => {
    image.hidden = true;
    if (entry.seekTimer) clearTimeout(entry.seekTimer);
    entry.seekTimer = null;
  };
  entry.onPaused = event => {
    if (!video.paused) return;
    if (event.type === 'seeked') {
      image.hidden = true;
      if (entry.seekTimer) clearTimeout(entry.seekTimer);
      entry.seekTimer = setTimeout(() => {
        entry.seekTimer = null;
        refreshFallback(entry);
      }, 180);
    } else {
      refreshFallback(entry);
    }
  };
  fallback = entry;
  if (!video.paused) video.pause();
  video.addEventListener('play', entry.onPlay);
  video.addEventListener('pause', entry.onPaused);
  video.addEventListener('seeked', entry.onPaused);
  // Pausing is part of entering fallback mode: a moving video cannot use a
  // static overlay without showing captions for the wrong moment.
  return refreshFallback(entry).then(() =>
    fallback === entry && image.dataset.ready === '1' ? 'shown' : 'failed');
}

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
  stopFallback();
  let lib;
  let track;
  try {
    [lib, track] = await Promise.all([loadJassub(), subtitleTrack(params)]);
  } catch {
    if (call !== latest) return 'stale';
    await hideSubtitles();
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
    return call === latest ? 'failed' : 'stale';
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
  stopFallback();
  await dropCurrent();
}

/* Показаны ли сейчас субтитры поверх этого плеера. */
export function subtitlesOn(video) {
  return !!current && current.video === video;
}
