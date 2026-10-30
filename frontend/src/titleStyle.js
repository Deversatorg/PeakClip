/* Оформление заголовка: значения ручек → переменные CSS для живого превью.

   Числа те же, что уходят в ASS (единицы холста 1080x1920), и пересчитываются
   здесь ровно так, как их читает libass при прожиге:

   - всё задано в единицах холста 1080x1920 и переводится в пиксели кадра
     одним множителем — ровно как это делает libass;
   - кегль вдобавок умножается на коэффициент шрифта: в ASS он означает высоту
     win-бокса, а не размер em (см. font_em_scale);
   - подложка рисуется в ASS отдельной фигурой под измеренным текстом: один
     ровный прямоугольник со скруглением на весь заголовок, поля вокруг текста
     заданы долями кегля (PLATE_PAD_X/Y в subtitles.py). Обводка при этом
     остаётся — в превью тоже.

   Умолчания и границы приходят с сервера (GET /api/title-style): держать их
   копию здесь означало бы обещать ползунком то, чего сервер не примет. */

const ENDPOINT = '/api/title-style';
const STORAGE_KEY = 'peakclip_title_style';

let cache = null;

export function loadTitleStyleMeta() {
  if (!cache) {
    cache = fetch(ENDPOINT)
      .then(r => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .catch(() => null);
  }
  return cache;
}

export function defaultsFor(meta, styleId) {
  const profiles = (meta && meta.profiles) || {};
  const chosen = profiles[styleId] || profiles.tiktok_classic;
  return chosen ? { ...chosen } : null;
}

/* Коэффициент свой у каждого шрифта: у профилей второго набора шрифты другие
   (у Russo One 0.83 против 0.64 у Montserrat). Общий em_scale — запасной для
   старого сервера, который ещё не отдаёт em_scales. */
export function emScaleOf(meta, styleId) {
  const own = Number(meta && meta.em_scales && meta.em_scales[styleId]);
  if (own > 0) return own;
  const value = Number(meta && meta.em_scale);
  return value > 0 ? value : 0.64;
}

export function baseSizeFor(meta, styleId) {
  const sizes = (meta && meta.base_size) || {};
  return sizes[styleId] || sizes.tiktok_classic || 108;
}

/* Запомненное оформление применяется к следующим клипам: подбирать его заново
   на каждый клип — это ровно та работа, ради которой ручки и добавлены. */
export function rememberStyle(values) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(values));
  } catch { /* приватный режим */ }
}

const NUMERIC = ['size', 'outline', 'shadow', 'plate_alpha', 'plate_radius', 'duration'];

/* Значение из памяти браузера могло остаться от прошлой версии или быть
   испорчено руками. Карточка считает по нему числа (toFixed) и рисует ползунки,
   поэтому строка вместо числа уронила бы отрисовку всего списка клипов. */
function sanitize(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const out = {};
  for (const name of NUMERIC) {
    const value = Number(raw[name]);
    if (Number.isFinite(value)) out[name] = value;
  }
  if (typeof raw.colour === 'string' && /^#[0-9a-f]{6}$/i.test(raw.colour)) out.colour = raw.colour;
  if (typeof raw.plate_colour === 'string' && /^#[0-9a-f]{6}$/i.test(raw.plate_colour)) {
    out.plate_colour = raw.plate_colour;
  }
  if (['top', 'center', 'bottom'].includes(raw.position)) out.position = raw.position;
  if (['intro', 'static'].includes(raw.mode)) out.mode = raw.mode;
  if (raw.plate !== undefined) out.plate = Boolean(raw.plate);
  return out;
}

/* Пресеты оформления: именованные наборы ручек, чтобы вернуться к удачному
   виду в один клик. Живут в памяти браузера, как и запомненное оформление:
   своего хранилища на сервере у заголовков пока нет. */
const PRESETS_KEY = 'peakclip_title_presets';
export const MAX_PRESETS = 20;
const presetListeners = new Set();
let presetSnapshot = null;

export function listPresets() {
  try {
    const raw = JSON.parse(localStorage.getItem(PRESETS_KEY) || '[]');
    if (!Array.isArray(raw)) return [];
    return raw
      .map(p => ({
        id: String((p && p.id) || ''),
        name: String((p && p.name) || '').slice(0, 40),
        values: sanitize(p && p.values),
      }))
      .filter(p => p.id && p.name && p.values && Object.keys(p.values).length);
  } catch {
    return [];
  }
}

export function getPresetSnapshot() {
  if (!presetSnapshot) presetSnapshot = listPresets();
  return presetSnapshot;
}

export function subscribePresets(listener) {
  presetListeners.add(listener);
  return () => presetListeners.delete(listener);
}

// Another tab writes localStorage without calling writePresets in this one.
// Invalidate the snapshot so mounted panels read the new list on notification.
if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('storage', event => {
    if (event.key !== PRESETS_KEY && event.key !== null) return;
    presetSnapshot = null;
    presetListeners.forEach(listener => listener());
  });
}

function writePresets(list) {
  try {
    localStorage.setItem(PRESETS_KEY, JSON.stringify(list));
  } catch { /* приватный режим: пресет проживёт до перезагрузки страницы */ }
  presetSnapshot = list;
  presetListeners.forEach(listener => listener());
  return list;
}

/* Одноимённый пресет перезаписывается, а не дублируется: «сохранить ещё раз»
   под тем же именем — это правка, а не второй пресет. */
export function savePreset(name, values) {
  const clean = String(name || '').trim().slice(0, 40);
  const style = sanitize(values);
  if (!clean || !style) return listPresets();
  const list = listPresets();
  const same = list.find(p => p.name.toLowerCase() === clean.toLowerCase());
  if (same) {
    same.values = style;
    same.name = clean;
    return writePresets(list);
  }
  const id = `p${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  return writePresets([...list, { id, name: clean, values: style }].slice(-MAX_PRESETS));
}

export function deletePreset(id) {
  return writePresets(listPresets().filter(p => p.id !== id));
}

export function recallStyle() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? sanitize(JSON.parse(raw)) : null;
  } catch {
    return null;
  }
}

function hexToRgba(hex, alpha) {
  const match = /^#?([0-9a-f]{6})$/i.exec(String(hex || ''));
  if (!match) return 'transparent';
  const value = match[1];
  const r = parseInt(value.slice(0, 2), 16);
  const g = parseInt(value.slice(2, 4), 16);
  const b = parseInt(value.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${Math.max(0, Math.min(1, Number(alpha) || 0))})`;
}

/* frameWidth — измеренная ширина плеера в пикселях. Без неё размеры не
   задаются вовсе: пусть лучше сработают запасные значения из CSS, чем превью
   соврёт масштабом. Раньше здесь были cqw и container-type на коробке плеера,
   но containment по инлайновому размеру считает ширину так, будто содержимого
   нет, и вертикальный клип (width:fit-content) схлопывался в полоску.

   Единицы те же, что в ASS: всё задано в холсте 1080 и переводится в пиксели
   кадра одним множителем. Исключение — кегль: в ASS он означает высоту
   win-бокса шрифта, а не размер em, поэтому умножается ещё на emScale
   (см. font_em_scale в subtitles.py). Без этого текст в превью выходил в
   полтора раза крупнее кадра и переносился на строку раньше времени.

   Межстрочное расстояние в ASS равно кеглю, то есть 1/emScale относительно
   размера шрифта в CSS. */
export function previewVars(values, baseSize = 108, frameWidth = null,
                            canvasWidth = 1080, emScale = 0.64) {
  const units = baseSize * (Number(values.size) || 1);
  const scale = Number(frameWidth) > 1 ? Number(frameWidth) / canvasWidth : null;
  const px = (canvasUnits) => `${((Number(canvasUnits) || 0) * scale).toFixed(2)}px`;

  const vars = {
    '--title-ink': values.colour,
    '--title-plate': values.plate ? hexToRgba(values.plate_colour, values.plate_alpha) : 'transparent',
    '--title-line': (1 / emScale).toFixed(3),
  };
  if (!scale) return vars;

  vars['--title-size'] = `${(units * emScale * scale).toFixed(2)}px`;
  vars['--title-stroke'] = px(values.outline);
  vars['--title-shadow'] = px(values.shadow);
  // Те же доли кегля, что PLATE_PAD_X/PLATE_PAD_Y в subtitles.py, и считаются
  // они от кегля в единицах холста, а не от нарисованного глифа.
  vars['--title-pad'] = values.plate
    ? `${(units * 0.16 * scale).toFixed(2)}px ${(units * 0.2 * scale).toFixed(2)}px`
    : '0px';
  vars['--title-radius'] = values.plate ? px(values.plate_radius) : '0px';
  return vars;
}

/* Поля, которые понимает сервер. Память браузера могла остаться от прошлой
   версии, и лишний ключ в запросе — это 422 и непонятная ошибка у человека,
   который всего лишь двигал ползунок. */
export const STYLE_FIELDS = [
  'colour', 'size', 'outline', 'shadow',
  'plate', 'plate_colour', 'plate_alpha', 'plate_radius', 'position', 'duration',
  'mode',
];

export function pickStyle(values) {
  if (!values) return null;
  const out = {};
  for (const name of STYLE_FIELDS) {
    if (values[name] !== undefined) out[name] = values[name];
  }
  return out;
}
