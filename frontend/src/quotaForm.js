/* Квота в форме запуска: остаток под кнопкой, цена записи до нажатия и
   потолки тарифа прямо в полях (этап 5).

   Отдельно от legacy.js, потому что к форме это прикручено, а не вросло:
   legacy.js зовёт отсюда три вещи — initQuotaForm при сборке формы,
   refreshQuota после прогона и quotaBlock/quotaErrorText перед запуском.

   Всё, что здесь решается, сервер решает ещё раз сам. Форма лишь говорит
   заранее то, что иначе прозвучало бы отказом после ожидания. */
import { quotaErrorText, quotaHint } from './quota.js';
import { readDevMode } from './useDevMode';

/* Заголовок «у меня включён DEV». Сам по себе он лимиты не снимает: сервер
   снимает их только тому, кому разрешено (администратору или всем на машине
   разработчика, см. app/jobs/quota.py unlimited). */
export function devHeaders() {
  return readDevMode() ? { 'X-Peakclip-Dev': '1' } : {};
}

let QUOTA = null;          // ответ /api/account/quota или null (гость, локальный режим)
let DURATION = null;       // длительность записи из поля ссылки, секунды
let durationUrl = '';      // для какой ссылки она получена
let durationToken = 0;     // ответ на устаревший запрос не должен затирать свежий
let durationTimer = null;
// Слушатели окна живут дольше формы: форма пересобирается при каждом возврате
// на главную, и без снятия старых слушателей их набиралось бы по одному за
// каждый визит.
let accountHandler = null;
let langHandler = null;
let devHandler = null;

const $ = (id) => document.getElementById(id);

function lang() {
  try { return localStorage.getItem('ui_lang') || 'ru'; } catch { return 'ru'; }
}

function t(key, fallback) {
  const dict = (window.translations && window.translations[lang()]) || {};
  return dict[key] || fallback;
}

function platform() {
  const checked = document.querySelector('input[name=platform]:checked');
  return checked ? checked.value : 'twitch';
}

/* Готовый Twitch Clip: минуты считаются по длине клипа, без пропусков. */
function clipMode() {
  const mode = document.querySelector('input[name=mode]:checked');
  return platform() === 'twitch' && !!mode && mode.value === 'clip';
}

function ignore() {
  // У YouTube поля пропуска скрыты и в запуск не уходят (legacy.js startJob).
  if (platform() === 'youtube') return { start: 0, end: 0 };
  if (clipMode()) return { start: 0, end: 0 };
  return { start: +($('ignoreStart') && $('ignoreStart').value) || 0,
           end: +($('ignoreEnd') && $('ignoreEnd').value) || 0 };
}

/* Строка под кнопкой «Запустить». */
function renderLine() {
  const line = $('quotaLine');
  if (!line) return;
  const hint = quotaHint(QUOTA, DURATION, ignore(), t, lang());
  if (!hint) {
    line.hidden = true;
    return;
  }
  line.hidden = false;
  line.textContent = hint.text;
  line.dataset.level = hint.level;
}

/* Потолки тарифа — прямо в полях, а не отказом после нажатия.

   Клипов больше потолка не набрать: у поля свой max, его уважают и стрелки,
   и кнопки «+/−». Качество выше тарифа видно, но выбрать его нельзя, и
   рядом написано почему — спрятанный вариант выглядел бы так, будто его нет
   вовсе. Без тарифа (гость, локальный инструмент) всё возвращается как было. */
function applyLimits() {
  // Лимиты сняты (режим разработчика) — форма как без тарифа.
  const limits = QUOTA && !QUOTA.unlimited ? QUOTA : null;
  const top = $('top');
  if (top) {
    const max = limits ? limits.plan.maxClips : 20;
    top.max = String(max);
    if (+top.value > max) {
      top.value = String(max);
      top.dispatchEvent(new Event('input', { bubbles: true }));
    }
  }

  const maxHeight = limits ? limits.plan.maxHeight : 1080;
  let switched = false;
  document.querySelectorAll('#resOpts .seg').forEach((seg) => {
    const input = seg.querySelector('input[name=resolution]');
    if (!input) return;
    const locked = parseInt(input.value, 10) > maxHeight;
    input.disabled = locked;
    seg.classList.toggle('is-locked', locked);
    let note = seg.querySelector('.seg__lock');
    if (locked && !note) {
      note = document.createElement('span');
      note.className = 'seg__lock';
      seg.querySelector('.seg__box').appendChild(note);
    }
    if (note) {
      note.hidden = !locked;
      note.textContent = t('quota_res_locked', 'в платном тарифе');
    }
    if (locked && input.checked) {
      input.checked = false;
      switched = true;
    }
  });
  if (switched) {
    const best = [...document.querySelectorAll('#resOpts input[name=resolution]')]
      .filter((input) => !input.disabled)
      .sort((a, b) => parseInt(b.value, 10) - parseInt(a.value, 10))[0];
    if (best) {
      best.checked = true;
      best.dispatchEvent(new Event('change', { bubbles: true }));
    }
  }
}

export async function refreshQuota() {
  try {
    const response = await fetch('/api/account/quota', { headers: devHeaders() });
    QUOTA = response.ok ? await response.json() : null;
  } catch {
    QUOTA = null;
  }
  applyLimits();
  renderLine();
  return QUOTA;
}

/* Длительность записи — как только в поле появилась ссылка.

   Только для вошедшего: гостю остаток не показывается, и ходить на площадку
   незачем. Запрос отложен на 700 мс, чтобы не стрелять на каждую букву, и
   ответ устаревшей ссылки не затирает свежий. */
function lookupDuration() {
  clearTimeout(durationTimer);
  const token = ++durationToken;
  const url = ($('url') && $('url').value.trim()) || '';
  if (!QUOTA || !url) {
    DURATION = null;
    durationUrl = '';
    renderLine();
    return;
  }
  const kind = platform();
  const clip = clipMode();
  const looksRight = kind === 'youtube'
    ? /(youtube\.com|youtu\.be)/i.test(url)
    : kind === 'kick'
      // Схема необязательна: сервер принимает и «kick.com/…» (sources.normalize).
      ? /^(?:https?:\/\/)?(?:www\.)?kick\.com\/[^/]+\/videos\/[0-9a-f-]{36}(?:[/?#]|$)/i.test(url)
      : clip
        ? /(clips\.twitch\.tv\/[\w-]+|twitch\.tv\/(?:[^/?#]+\/)?clip\/[\w-]+)/i.test(url)
        : /twitch\.tv\/videos\/\d+/i.test(url);
  if (!looksRight) {
    DURATION = null;
    durationUrl = '';
    renderLine();
    return;
  }
  // Ключ — ссылка вместе с режимом: одна и та же строка в «Пиках» и в
  // «Готовом клипе» спрашивается у разных маршрутов.
  const key = `${clip ? 'clip' : kind}:${url}`;
  if (key === durationUrl) return;
  const endpoint = clip ? '/api/twitch/clip-info' : `/api/${kind}/info`;
  durationTimer = setTimeout(async () => {
    try {
      const response = await fetch(`${endpoint}?url=${encodeURIComponent(url)}`);
      const data = response.ok ? await response.json() : null;
      if (token !== durationToken) return;
      DURATION = data && data.duration ? Number(data.duration) : null;
      // Запоминаем ссылку только с ответом: после отказа площадки (502) та
      // же ссылка спрашивается снова, а не остаётся без цены навсегда.
      durationUrl = DURATION ? key : '';
    } catch {
      if (token !== durationToken) return;
      DURATION = null;
    }
    renderLine();
  }, 700);
}

/* Почему запускать незачем — или пустая строка. legacy.js спрашивает это
   перед отправкой: запись, которая заведомо не влезет, воркер всё равно
   отобьёт, но уже после очереди и ожидания. */
export function quotaBlock() {
  const hint = quotaHint(QUOTA, DURATION, ignore(), t, lang());
  return hint && hint.level === 'block' ? hint.text : '';
}

export function quotaRefusal(detail) {
  return quotaErrorText(detail, t, lang());
}

export function initQuotaForm() {
  const url = $('url');
  if (url) {
    url.addEventListener('input', lookupDuration);
    url.addEventListener('change', lookupDuration);
  }
  document.querySelectorAll('input[name=platform], input[name=mode]').forEach((input) => {
    input.addEventListener('change', () => { durationUrl = ''; lookupDuration(); });
  });
  ['ignoreStart', 'ignoreEnd'].forEach((id) => {
    if ($(id)) $(id).addEventListener('input', renderLine);
  });

  // Вошли или вышли в окне входа — остаток и потолки другого человека.
  if (accountHandler) window.removeEventListener('peakclip:account', accountHandler);
  accountHandler = () => { refreshQuota().then(lookupDuration); };
  window.addEventListener('peakclip:account', accountHandler);
  // Язык сменили — строка собрана из словаря и должна пересобраться.
  if (langHandler) window.removeEventListener('peakclip:lang', langHandler);
  langHandler = () => { applyLimits(); renderLine(); };
  window.addEventListener('peakclip:lang', langHandler);
  // DEV переключили — сервер решает заново, сняты ли лимиты.
  if (devHandler) window.removeEventListener('peakclip:devmode', devHandler);
  devHandler = () => { refreshQuota(); };
  window.addEventListener('peakclip:devmode', devHandler);

  refreshQuota().then(lookupDuration);
}
