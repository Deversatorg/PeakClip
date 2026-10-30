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

/* Дорожка — расшифровка речи из прогона конкретного человека. После смены
   аккаунта тот же адрес снова проходит проверку доступа на сервере, а запрос,
   ещё ждущий ответа, и показанные субтитры прошлой сессии снимаются. */
export function clearSubtitleTracks() {
  tracks.clear();
  void hideSubtitles();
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
    // Сбой сети не должен застрять в кэше навсегда. Запоздавший отказ
    // старой сессии не стирает дорожку, уже запрошенную после смены аккаунта.
    request.then((body) => { if (!body && tracks.get(query) === request) tracks.delete(query); });
  }
  return tracks.get(query);
}

/* Статичный запасной кадр (P 9d3f9e4): если JASSUB не запустился, сервер
   рисует субтитры на кадре клипа. Запрос идёт только на паузе; при
   воспроизведении кадр сразу прячется, чтобы не показать подписи не того
   момента. Один кадр на паузу или перемотку, старые запросы отменяются. */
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

/* Ответ: 'shown' — кадр показан, 'failed' — сервер его не нарисовал. */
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
  // Пауза — часть входа в этот режим: на идущем видео статичный кадр показал
  // бы подписи не того момента.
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
export function createSubtitleOverlay({ load = loadJassub, getTrack = subtitleTrack, render = repaint } = {}) {
  let current = null;
  let latest = 0;
  // Renderer calls are stateful and often asynchronous. Keep every operation
  // that can touch the renderer in one ordered lane.
  let lane = Promise.resolve();
  const enqueue = (operation) => {
    const result = lane.then(operation, operation);
    lane = result.catch(() => {});
    return result;
  };

  async function drop(entry = current) {
    if (!entry) return;
    if (current === entry) current = null;
    try { await entry.jassub.destroy(); } catch { /* Already destroyed. */ }
    if (entry.jassub._canvas?.isConnected) entry.jassub._canvas.remove();
  }

  /** createCanvas (P 086a6c8): со вставкой JASSUB рисует на отдельном слое
     поверх составного кадра, а не рядом с video.
     @param {(() => any) | null} [createCanvas] */
  async function show(video, params, createCanvas = null) {
    const call = ++latest;
    stopFallback();
    let lib;
    let track;
    try { [lib, track] = await Promise.all([load(), getTrack(params)]); }
    catch {
      if (call === latest) await hide();
      return 'failed';
    }
    if (call !== latest) return 'stale';

    return enqueue(async () => {
      if (call !== latest) return 'stale';
      if (!track || !track.ass) {
        await drop();
        return call !== latest ? 'stale' : track ? 'empty' : 'failed';
      }
      const fonts = (track.fonts || []).map((url) => new URL(url, location.href).href);
      let entry = current;
      let canvas = null;
      try {
        if (entry && (entry.video !== video || entry.customCanvas !== !!createCanvas)) {
          await drop(entry);
          entry = null;
        }
        if (entry?.failed) {
          await drop(entry);
          entry = null;
        }
        if (call !== latest) return 'stale';
        if (!entry) {
          canvas = createCanvas ? createCanvas() : null;
          const jassub = new lib.JASSUB({
            video, ...(canvas ? { canvas } : {}), subContent: track.ass, workerUrl: lib.workerUrl,
            wasmUrl: lib.wasmUrl, modernWasmUrl: lib.modernWasmUrl, fonts,
            // Fonts are supplied explicitly; do not prompt for local font access.
            queryFonts: false,
          });
          entry = { video, jassub, fonts: new Set(fonts), customCanvas: !!createCanvas };
          current = entry;
          await jassub.ready;
        } else {
          const missing = fonts.filter((url) => !entry.fonts.has(url));
          if (missing.length) {
            await entry.jassub.renderer.addFonts(missing);
            missing.forEach((url) => entry.fonts.add(url));
          }
          if (call !== latest) return 'stale';
          await entry.jassub.renderer.setTrack(track.ass);
        }
        if (call !== latest) return 'stale';
        await render(entry);
        return call === latest ? 'shown' : 'stale';
      } catch {
        // A newer request may arrive while this renderer operation is pending.
        // Retire this entry by identity and let that request replace it.
        if (canvas && canvas.isConnected) canvas.remove();
        if (entry) entry.failed = true;
        if (current === entry && call === latest) await drop(entry);
        return call === latest ? 'failed' : 'stale';
      }
    });
  }

  async function hide() {
    latest += 1;
    stopFallback();
    await enqueue(() => drop());
  }
  return { show, hide, isOn: (video) => !!current && current.video === video };
}

const overlay = createSubtitleOverlay();
export const showSubtitles = (...args) => overlay.show(...args);
export const hideSubtitles = () => overlay.hide();
export const subtitlesOn = (video) => overlay.isOn(video);
