import { useCallback, useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { clipRef, settledMarks, storedKeysFor } from './historyView.js';

/* Действия в истории: звезда, булавка, удаление, очистка (план 2026-10-05).

   Отметки — сразу на странице, запрос — следом. Откажет сервер — отметка
   снимается, и об этом говорит сообщение: молча вернуть звезду значило бы
   оставить человека гадать, нажал ли он вообще.

   Удаление — как в окне прогона (editorPageActions, DELETE_DELAY): карточка
   схлопывается сразу, запрос уходит через UNDO_MS, и «Отменить» в эти
   секунды его просто не шлёт. Закрытая до срока вкладка ничего не удаляет —
   так же, как на главной. А уход со вкладки истории внутри профиля
   отправляет отложенное сразу: человек нажал «Удалить» и ушёл в настройки —
   он ждёт, что нарезки больше нет, а не что она вернётся при следующем
   заходе. */

export const UNDO_MS = 5000;
// Сколько ждать перед перечитыванием после очистки: столько схлопывается
// карточка (.prof__run[data-gone], ProfilePage.css).
const CLEAR_SETTLE_MS = 360;

// Причины отказа — по коду сервера (jobs/history_manage, jobs/clip_manage).
const RUN_REFUSALS = {
  extension_active: ['prof_del_err_extension', 'Нарезка не удалена: по ней ещё режутся клипы. Удалите её, когда они будут готовы.'],
  render_pending: ['prof_del_err_render', 'Нарезка не удалена: её клип сейчас перерисовывается. Удалите её, когда перерисовка закончится.'],
  run_expired: ['prof_del_err_expired', 'Файлы прогона удаляются. Попробуйте чуть позже.'],
};
const CLIP_REFUSALS = {
  run_active: ['js_del_err_run_active', 'Дождитесь конца нарезки: пока она идёт, клипы удалять нельзя'],
  comparison: ['js_del_err_comparison', 'В слепом сравнении клипы не удаляются'],
  render_pending: ['js_del_err_render', 'Клип сейчас перерисовывается — удалите его, когда перерисовка закончится'],
  clip_busy: ['js_del_err_busy', 'Клип сейчас заменяется — удалите его, когда замена закончится'],
};

async function send(url, init) {
  try {
    return await fetch(url, init);
  } catch {
    return null;   // сеть: тот же исход, что и отказ, — вернуть как было
  }
}

async function refusalCode(response) {
  try {
    return ((await response.json()).detail || {}).code || '';
  } catch {
    return '';
  }
}

function shorten(text, limit = 42) {
  const value = String(text || '').trim();
  return value.length > limit ? value.slice(0, limit - 1).trimEnd() + '…' : value;
}

/* Выбор музыки и вставки, запомненный редактором в браузере, удалённому не
   нужен. Ошибку хранилища (приватный режим) глотаем: это уборка, не дело. */
function forgetStored(runId, candidateId) {
  try {
    const keys = Object.keys(window.localStorage);
    for (const key of storedKeysFor(keys, runId, candidateId)) window.localStorage.removeItem(key);
  } catch { /* приватный режим */ }
}

/* Переезд карточки между блоками (булавка) — FLIP: положения карточек
   замеряются до обновления и после, и каждая плавно доезжает от старого места
   до нового сдвигом (transform) через Web Animations. Сдвиг двигает уже
   нарисованный слой на видеокарте — ни снимков, ни перерисовки.

   Раньше здесь были View Transitions: браузер снимал карточки в отдельные
   слои и смешивал их со снимком страницы, и на длинной истории переход
   ронял кадры сильнее любой другой анимации — даже когда снимали только
   переезжающую карточку. Просят меньше движения, вкладка скрыта или нет
   Web Animations — просто обновление. */
const reducedMotion = () => !!(window.matchMedia
  && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

const FLIP_EASE = 'cubic-bezier(.2, .8, .2, 1)';

/* Кого двигать: нарезки и заголовки дней на экране и чуть за его краями —
   остальные встают на место вне поля зрения, и тратить на них кадры незачем. */
function flipTargets() {
  const top = -200;
  const bottom = window.innerHeight + 200;
  return [...document.querySelectorAll('.prof__hist [data-run-id], .prof__hist .prof__dayhead')]
    .filter((node) => {
      if (node.closest('[data-gone="true"]')) return false;
      const box = node.getBoundingClientRect();
      return box.bottom > top && box.top < bottom;
    });
}

function animateLayout(update, after, runId) {
  const run = () => {
    flushSync(update);
    if (after) after();
  };
  const hist = document.querySelector('.prof__hist');
  if (!hist || reducedMotion() || document.visibilityState !== 'visible'
      || typeof Element.prototype.animate !== 'function') {
    run();
    return;
  }
  const selector = `.prof__hist [data-run-id="${runId}"]`;
  const moving = document.querySelector(selector);
  const fromMoving = moving ? moving.getBoundingClientRect().top : null;
  const before = new Map(flipTargets().map((node) => [node, node.getBoundingClientRect().top]));
  run();

  const animations = [];
  // Соседи: сдвиг со старого места на новое.
  for (const [node, top] of before) {
    if (node === moving || !node.isConnected) continue;
    const dy = top - node.getBoundingClientRect().top;
    if (Math.abs(dy) < 1) continue;
    animations.push(node.animate(
      [{ transform: `translateY(${dy}px)` }, { transform: 'none' }],
      { duration: 340, easing: FLIP_EASE }));
  }
  // Переехавшая карточка — новый узел (React собрал её в другом блоке): она
  // летит поверх соседей с лёгкой тенью и чуть дольше — путь бывает длинным.
  const landed = document.querySelector(selector);
  if (landed && fromMoving !== null) {
    const dy = fromMoving - landed.getBoundingClientRect().top;
    if (Math.abs(dy) >= 1) {
      landed.classList.add('is-flying');
      animations.push(landed.animate(
        [{ transform: `translateY(${dy}px)` }, { transform: 'scale(1.01)', offset: 0.85 },
         { transform: 'none' }],
        { duration: 460, easing: FLIP_EASE }));
    }
  }
  if (!animations.length) return;
  // Пока карточки едут, блоки дней их не обрезают (.prof__hist.is-reflowing).
  hist.classList.add('is-reflowing');
  Promise.allSettled(animations.map((animation) => animation.finished)).then(() => {
    hist.classList.remove('is-reflowing');
    if (landed) landed.classList.remove('is-flying');
  });
}

// Сколько играет «вдавливание» булавки до переезда карточки (.hbtn--pin[data-anim]).
const PRESS_MS = 170;

const without = (set, value) => {
  if (!set.has(value)) return set;
  const next = new Set(set);
  next.delete(value);
  return next;
};
const withValue = (set, value) => (set.has(value) ? set : new Set(set).add(value));

export function useHistoryActions({ runs, t, onChanged }) {
  const [goneRuns, setGoneRuns] = useState(() => new Set());
  const [goneClips, setGoneClips] = useState(() => new Set());
  const [pins, setPins] = useState(() => new Map());
  const [favs, setFavs] = useState(() => new Map());
  const [rates, setRates] = useState(() => new Map());
  const [toasts, setToasts] = useState([]);
  const [emptied, setEmptied] = useState(false);

  // Идущие операции: ждут «Отменить» или уже отправлены. Пока операция здесь,
  // её карточка остаётся схлопнутой при любой перерисовке списка.
  const active = useRef(new Map());
  const latest = useRef(new Map());   // ключ отметки → номер последнего нажатия
  const toastSeq = useRef(0);
  const changed = useRef(onChanged);
  useEffect(() => { changed.current = onChanged; }, [onChanged]);
  const serverRuns = useRef(runs);
  useEffect(() => { serverRuns.current = runs; }, [runs]);

  const dismiss = useCallback((id) => {
    setToasts((list) => list.filter((toast) => toast.id !== id));
  }, []);

  const toast = useCallback((text, options = {}) => {
    toastSeq.current += 1;
    const id = toastSeq.current;
    setToasts((list) => [...list, { id, text, ...options }]);
    if (!options.undo) setTimeout(() => dismiss(id), 6000);
    return id;
  }, [dismiss]);

  const sessionGone = useCallback(() => {
    toast(t('prof_err_signin', 'Сессия закончилась — войдите снова, чтобы продолжить.'), { error: true });
  }, [t, toast]);

  /* Новый ответ сервера: удалённое из него уже ушло само, а отметки, которые
     сервер подтвердил, больше не нужны. Схлопнутым остаётся только то, что
     ещё ждёт «Отменить» или летит на сервер. */
  useEffect(() => {
    const busy = active.current;
    setGoneRuns((prev) => new Set([...prev].filter((id) => busy.has('run:' + id))));
    setGoneClips((prev) => new Set([...prev].filter((ref) => busy.has('clip:' + ref))));
    setPins((prev) => settledMarks(runs, prev, new Map()).pins);
    setFavs((prev) => settledMarks(runs, new Map(), prev).favs);
    setRates((prev) => (prev.size ? settledMarks(runs, new Map(), new Map(), prev).rates : prev));
  }, [runs]);

  /* Отложенное удаление: общий ход для нарезки и клипа. */
  const schedule = useCallback(({ id, text, url, hide, restore, refusals, done, onUndo, accepted }) => {
    if (active.current.has(id)) return;
    hide();
    setEmptied(true);
    let toastId = 0;
    const commit = async ({ keepalive = false } = {}) => {
      const entry = active.current.get(id);
      if (!entry || entry.sent) return;
      entry.sent = true;
      clearTimeout(entry.timer);
      dismiss(toastId);
      const response = await send(url, { method: 'DELETE', keepalive });
      active.current.delete(id);
      if (response?.status === 202 && accepted) {
        done();
        toast(accepted);
        if (changed.current) changed.current();
        return;
      }
      // 404 — на сервере этого уже нет (удалили из другой вкладки): цель достигнута.
      if (response && (response.status === 204 || response.status === 404)) {
        done();
        if (changed.current) changed.current();
        return;
      }
      restore();
      if (response && response.status === 401) { sessionGone(); return; }
      const code = response ? await refusalCode(response) : '';
      const [key, fallback] = refusals[code] || ['prof_del_err', 'Не получилось удалить. Попробуйте ещё раз.'];
      toast(t(key, fallback), { error: true });
    };
    const undo = () => {
      const entry = active.current.get(id);
      if (!entry || entry.sent) return;
      clearTimeout(entry.timer);
      active.current.delete(id);
      dismiss(toastId);
      restore();
      if (onUndo) onUndo();
    };
    toastId = toast(text, { undo });
    active.current.set(id, { timer: setTimeout(commit, UNDO_MS), commit, sent: false });
  }, [dismiss, sessionGone, t, toast]);

  const deleteRun = useCallback((run, title, onUndo) => {
    schedule({
      id: 'run:' + run.runId,
      text: t('prof_run_deleted', 'Нарезка «{title}» удалена').replace('{title}', shorten(title)),
      url: `/api/runs/${encodeURIComponent(run.runId)}`,
      hide: () => setGoneRuns((prev) => withValue(prev, run.runId)),
      restore: () => setGoneRuns((prev) => without(prev, run.runId)),
      refusals: RUN_REFUSALS,
      done: () => forgetStored(run.runId),
      accepted: run.kind === 'stream' ? t('stream_deleting', 'Завершаем и удаляем') : null,
      onUndo,
    });
  }, [schedule, t]);

  const deleteClip = useCallback((run, clip, onUndo) => {
    const ref = clipRef(run.runId, clip.key);
    schedule({
      id: 'clip:' + ref,
      text: clip.title
        ? t('prof_clip_deleted', 'Клип «{title}» удалён').replace('{title}', shorten(clip.title))
        : t('js_clip_deleted', 'Клип удалён'),
      url: `/api/jobs/${encodeURIComponent(run.runId)}/clips/${encodeURIComponent(clip.key)}`,
      hide: () => setGoneClips((prev) => withValue(prev, ref)),
      restore: () => setGoneClips((prev) => without(prev, ref)),
      refusals: CLIP_REFUSALS,
      done: () => forgetStored(run.runId, clip.candidateId),
      onUndo,
    });
  }, [schedule, t]);

  /* Отметка: на странице сразу, на сервере следом. Отвечает только последнее
     нажатие — два быстрых щелчка не должны закончиться ответом первого. */
  const mark = useCallback(async ({ key, apply, revert, url, body, errorKey, errorText }) => {
    const n = (latest.current.get(key) || 0) + 1;
    latest.current.set(key, n);
    apply();
    const response = await send(url, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (latest.current.get(key) !== n) return null;
    if (response && response.ok) return response.json().catch(() => ({}));
    revert();
    if (response && response.status === 401) sessionGone();
    else toast(t(errorKey, errorText), { error: true });
    return null;
  }, [sessionGone, t, toast]);

  const togglePin = useCallback((run, afterMove) => {
    const pinned = !run.pinned;
    const drop = () => setPins((prev) => {
      const next = new Map(prev);
      next.delete(run.runId);
      return next;
    });
    return mark({
      key: 'pin:' + run.runId,
      // Сначала булавка вдавливается, потом карточка переезжает: отклик на
      // нажатие — там, куда смотрит человек, а движение — следом.
      apply: () => setTimeout(() => animateLayout(() => setPins((prev) => new Map(prev).set(run.runId, {
        pinned, pinnedAt: pinned ? new Date().toISOString() : null,
      })), afterMove, run.runId), reducedMotion() ? 0 : PRESS_MS),
      revert: () => animateLayout(drop, afterMove, run.runId),
      url: `/api/runs/${encodeURIComponent(run.runId)}/pin`,
      body: { pinned },
      errorKey: 'prof_pin_err',
      errorText: 'Не получилось закрепить. Попробуйте ещё раз.',
    }).then((answer) => {
      // Время закрепления — серверное: по нему стоит порядок в блоке.
      if (answer && answer.pinned) {
        setPins((prev) => new Map(prev).set(run.runId, { pinned: true, pinnedAt: answer.pinnedAt }));
      }
    });
  }, [mark]);

  const toggleFavorite = useCallback((run, clip) => {
    const ref = clipRef(run.runId, clip.key);
    const favorite = !clip.favorite;
    return mark({
      key: 'fav:' + ref,
      apply: () => setFavs((prev) => new Map(prev).set(ref, favorite)),
      revert: () => setFavs((prev) => {
        const next = new Map(prev);
        next.delete(ref);
        return next;
      }),
      url: `/api/runs/${encodeURIComponent(run.runId)}/clips/${encodeURIComponent(clip.key)}/favorite`,
      body: { favorite },
      errorKey: 'prof_fav_err',
      errorText: 'Не получилось обновить избранное. Попробуйте ещё раз.',
    });
  }, [mark]);

  /* Оценка беты, которую сервер подтвердил (ClipVote.jsx шлёт запрос сам).
     Запоминается вместе с тем, что о ней говорил ответ истории (`over`):
     поверх именно его она и накладывается (historyView.applyMarks). */
  const rememberRating = useCallback((run, clip, rating) => {
    const ref = clipRef(run.runId, clip.key);
    const raw = serverRuns.current.find((one) => one.runId === run.runId);
    const rawClip = raw && (raw.clips || []).find((one) => one.key === clip.key);
    setRates((prev) => new Map(prev).set(ref, {
      rating: rating || null, over: (rawClip && rawClip.rating) || null,
    }));
  }, []);

  /* Очистка всей истории — после окна подтверждения. Отложенные удаления
     входят в неё и так: их «Отменить» больше не нужно. Возвращает ответ
     сервера или бросает ошибку с кодом — её текст показывает окно. */
  const clearAll = useCallback(async (runIds) => {
    const response = await send('/api/runs/clear', { method: 'POST' });
    if (!response || !response.ok) {
      const error = new Error('clear failed');
      error.code = response && response.status === 401 ? 'signin' : 'failed';
      throw error;
    }
    const result = await response.json();
    for (const [id, entry] of active.current) {
      if (entry.sent) continue;
      clearTimeout(entry.timer);
      active.current.delete(id);
    }
    setToasts((list) => list.filter((item) => !item.undo));
    for (const runId of runIds) forgetStored(runId);
    setEmptied(true);
    // Всё схлопывается сразу, а список перечитывается, когда схлопнулось:
    // пропущенные сервером (занятые) нарезки вернутся на место из ответа.
    setGoneRuns(new Set(runIds));
    setTimeout(() => { if (changed.current) changed.current(); }, CLEAR_SETTLE_MS);
    return result;
  }, []);

  /* Уход со вкладки истории: отложенное отправляется сразу (см. выше). */
  useEffect(() => () => {
    for (const entry of active.current.values()) entry.commit({ keepalive: true });
  }, []);

  return {
    goneRuns, goneClips, pins, favs, rates, toasts, emptied,
    toast, dismiss, deleteRun, deleteClip, togglePin, toggleFavorite, rememberRating, clearAll,
  };
}
