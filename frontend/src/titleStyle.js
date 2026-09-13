/* Оформление заголовка: значения ручек → переменные CSS для живого превью.

   Числа те же, что уходят в ASS (единицы холста 1080x1920), и пересчитываются
   здесь ровно так, как их читает libass при прожиге:

   - кегль задан долей ширины холста, поэтому в превью это та же доля от
     измеренной ширины плеера (в пикселях);
   - обводка и тень заданы в тех же единицах, поэтому относительно кегля они
     доли em;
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
  if (raw.plate !== undefined) out.plate = Boolean(raw.plate);
  return out;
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

/* frameWidth — измеренная ширина плеера в пикселях. Без неё кегль не задаётся
   вовсе: пусть лучше сработает запасное значение из CSS, чем превью соврёт
   масштабом. Раньше здесь были cqw и container-type на коробке плеера, но
   containment по инлайновому размеру считает ширину так, будто содержимого
   нет, и вертикальный клип (width:fit-content) схлопывался в полоску. */
export function previewVars(values, baseSize = 108, frameWidth = null, canvasWidth = 1080) {
  const size = baseSize * (Number(values.size) || 1);
  const em = (units) => `${((Number(units) || 0) / size).toFixed(3)}em`;
  const vars = {
    '--title-ink': values.colour,
    '--title-stroke': em(values.outline),
    '--title-shadow': em(values.shadow),
    '--title-plate': values.plate ? hexToRgba(values.plate_colour, values.plate_alpha) : 'transparent',
    // Те же доли кегля, что PLATE_PAD_X/PLATE_PAD_Y в subtitles.py.
    '--title-pad': values.plate ? '0.16em 0.2em' : '0em',
    '--title-radius': values.plate ? em(values.plate_radius) : '0em',
  };
  const width = Number(frameWidth);
  if (width > 1) vars['--title-size'] = `${((size / canvasWidth) * width).toFixed(2)}px`;
  return vars;
}

/* Поля, которые понимает сервер. Память браузера могла остаться от прошлой
   версии, и лишний ключ в запросе — это 422 и непонятная ошибка у человека,
   который всего лишь двигал ползунок. */
export const STYLE_FIELDS = [
  'colour', 'size', 'outline', 'shadow',
  'plate', 'plate_colour', 'plate_alpha', 'plate_radius', 'position', 'duration',
];

export function pickStyle(values) {
  if (!values) return null;
  const out = {};
  for (const name of STYLE_FIELDS) {
    if (values[name] !== undefined) out[name] = values[name];
  }
  return out;
}
