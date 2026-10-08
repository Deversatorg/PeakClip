/* Форматирование для профиля: время, даты, объёмы, названия методов.

   Чистые функции без DOM, поэтому их проверяет app/tests/test_account_ui.cjs.
   Собраны в одном месте, потому что одну и ту же длительность показывают три
   вкладки, и три разных написания «2:04:40» выглядели бы как три разных
   продукта. */

export function hms(totalSeconds) {
  const seconds = Math.max(0, Math.round(Number(totalSeconds) || 0));
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  const mm = h ? String(m).padStart(2, '0') : String(m);
  return (h ? `${h}:` : '') + `${mm}:${String(s).padStart(2, '0')}`;
}

export function duration(seconds, lang = 'ru') {
  const value = Math.max(0, Math.round(Number(seconds) || 0));
  const sUnit = (lang === 'en' || lang === 'pl') ? 's' : 'с';
  return value < 60 ? `${value} ${sUnit}` : hms(value);
}

export function hours(value, lang = 'ru') {
  const number = Number(value) || 0;
  const locale = lang === 'en' ? 'en-US' : (lang === 'pl' ? 'pl-PL' : 'ru-RU');
  return number.toLocaleString(locale, { maximumFractionDigits: 1 });
}

export function gigabytes(bytes, lang = 'ru') {
  const locale = lang === 'en' ? 'en-US' : (lang === 'pl' ? 'pl-PL' : 'ru-RU');
  return (Math.max(0, Number(bytes) || 0) / 1e9).toLocaleString(locale,
    { maximumFractionDigits: 1 });
}

/* Объём для человека: «340 МБ», «3,2 ГБ». Окно очистки истории говорит,
   сколько места освободится, и «0 ГБ» на сотне мегабайт читалось бы как
   «нечего освобождать». */
export function humanBytes(bytes, lang = 'ru') {
  const value = Math.max(0, Number(bytes) || 0);
  const ru = lang === 'ru';
  const pl = lang === 'pl';
  const [size, unit] = value >= 1e9 ? [value / 1e9, ru ? 'ГБ' : 'GB']
    : value >= 1e6 ? [value / 1e6, ru ? 'МБ' : 'MB']
      : [value / 1e3, ru ? 'КБ' : 'KB'];
  const digits = size < 10 && value >= 1e9 ? 1 : 0;
  const locale = ru ? 'ru-RU' : (pl ? 'pl-PL' : 'en-US');
  return `${size.toLocaleString(locale, { maximumFractionDigits: digits })} ${unit}`;
}

const DAY = { day: 'numeric', month: 'long' };

/* Дата без года, если год текущий: «8 сентября» читается быстрее, чем
   «8 сентября 2026 г.», а год важен только для прошлогодних прогонов. */
export function dayLabel(iso, now = new Date(), lang = 'ru') {
  if (typeof now === 'string') {
    lang = now;
    now = new Date();
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const options = date.getFullYear() === now.getFullYear() ? DAY : { ...DAY, year: 'numeric' };
  const locale = lang === 'pl' ? 'pl-PL' : (lang === 'en' ? 'en-US' : 'ru-RU');
  return date.toLocaleDateString(locale, options);
}

export function dayKey(iso) {
  return String(iso || '').slice(0, 10);
}

export function timeLabel(iso, lang = 'ru') {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const locale = lang === 'pl' ? 'pl-PL' : (lang === 'en' ? 'en-US' : 'ru-RU');
  return date.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' });
}

function pluralCountLabel(count, key, t, lang, fallback) {
  const form = new Intl.PluralRules(lang).select(count);
  return `${count} ${t(`${key}_${form}`, fallback)}`;
}

export function runCountLabel(count, t, lang = 'ru') {
  return pluralCountLabel(count, 'prof_count_runs', t, lang, 'прогонов');
}

export function clipCountLabel(count, t, lang = 'ru') {
  return pluralCountLabel(count, 'prof_count_clips', t, lang, 'клипов');
}

/* Названия методов отбора — те же слова, что в форме запуска: человек не должен
   догадываться, что «local_ml» в истории и «Чат + ML» в форме одно и то же. */
export const METHOD_LABEL = {
  off: 'По реакции чата',
  heuristic: 'Проверочная формула',
  ollama: 'AI-редактор',
  local_ml: 'Чат и ML',
  local_ml_only: 'Умный отбор',
};

export const METHOD_LABEL_PL = {
  off: 'Według reakcji czatu',
  heuristic: 'Formuła weryfikacyjna',
  ollama: 'Edytor AI',
  local_ml: 'Czat i ML',
  local_ml_only: 'Inteligentny wybór',
};

export const METHOD_LABEL_EN = {
  off: 'By chat reaction',
  heuristic: 'Verification formula',
  ollama: 'AI editor',
  local_ml: 'Chat and ML',
  local_ml_only: 'Smart selection',
};

export const STATUS_LABEL = {
  ok: 'готово',
  degraded: 'без переранжирования',
  partial: 'часть клипов',
  empty: 'ничего не нашлось',
  error: 'сбой',
  // Отменённый человеком прогон — не сбой: называть его сбоем значило бы
  // обвинять сервис в том, чего он не делал.
  cancelled: 'отменён',
};

export const STATUS_LABEL_PL = {
  ok: 'gotowe',
  degraded: 'bez ponownego rankingu',
  partial: 'część klipów',
  empty: 'nic nie znaleziono',
  error: 'błąd',
  cancelled: 'anulowano',
};

export const STATUS_LABEL_EN = {
  ok: 'ready',
  degraded: 'no reranking',
  partial: 'partial clips',
  empty: 'nothing found',
  error: 'error',
  cancelled: 'cancelled',
};

export const VERTICAL_LABEL = {
  off: 'горизонт',
  blur: '9:16 размытие',
  crop: '9:16 обрезка',
  static: '9:16 рамка',
  smart: '9:16 слежение',
  speakers: '9:16 по губам',
  asd: '9:16 по говорящему',
  auto: '9:16 авто',
};

export const VERTICAL_LABEL_PL = {
  off: 'poziomo',
  blur: '9:16 rozmycie',
  crop: '9:16 kadrowanie',
  static: '9:16 ramka',
  smart: '9:16 śledzenie',
  speakers: '9:16 ruch warg',
  asd: '9:16 mówca',
  auto: '9:16 auto',
};

export const VERTICAL_LABEL_EN = {
  off: 'horizontal',
  blur: '9:16 blur',
  crop: '9:16 crop',
  static: '9:16 frame',
  smart: '9:16 tracking',
  speakers: '9:16 by lips',
  asd: '9:16 active speaker',
  auto: '9:16 auto',
};

export function methodLabel(reranker, lang = 'ru') {
  const dict = lang === 'pl' ? METHOD_LABEL_PL : (lang === 'en' ? METHOD_LABEL_EN : METHOD_LABEL);
  return dict?.[reranker] || METHOD_LABEL[reranker] || reranker;
}

export function statusLabel(status, lang = 'ru') {
  const dict = lang === 'pl' ? STATUS_LABEL_PL : (lang === 'en' ? STATUS_LABEL_EN : STATUS_LABEL);
  return dict?.[status] || STATUS_LABEL[status] || status;
}

export function verticalLabel(vertical, lang = 'ru') {
  const dict = lang === 'pl' ? VERTICAL_LABEL_PL : (lang === 'en' ? VERTICAL_LABEL_EN : VERTICAL_LABEL);
  return dict?.[vertical] || VERTICAL_LABEL[vertical] || vertical;
}

/* Прогоны по дням, свежие сверху. Группировка нужна истории: без неё двадцать
   полос подряд читаются как один список без ритма. */
export function groupByDay(runs) {
  const days = new Map();
  // Идущий прогон — первым в своём дне (решение 2026-10-07), даже если часы
  // сервера и браузера разошлись и время старта соседа вышло позже.
  const order = (a, b) => (!!b.live - !!a.live) || (a.startedAt < b.startedAt ? 1 : -1);
  for (const run of [...runs].sort(order)) {
    const key = dayKey(run.startedAt);
    if (!days.has(key)) days.set(key, { key, iso: run.startedAt, runs: [] });
    days.get(key).runs.push(run);
  }
  return [...days.values()];
}

/* Буква в кружке аватара. Пустое имя — «?», а не пустой кружок. */
export function initialOf(name) {
  const trimmed = String(name ?? '').trim();
  return trimmed ? trimmed[0].toLocaleUpperCase('ru') : '?';
}

/* Сводка в шапке профиля — считается по истории с сервера, а не хранится
   отдельным числом, которое однажды разошлось бы со списком под ним. */
export function accountStats(runs) {
  const clips = runs.reduce((sum, run) => sum + run.clips.length, 0);
  const scannedHours = runs.reduce((sum, run) => sum + run.vodDurationSec, 0) / 3600;
  const lastRunAt = runs.reduce(
    (latest, run) => (!latest || run.startedAt > latest ? run.startedAt : latest), '');
  return { clips, runs: runs.length, scannedHours, lastRunAt };
}
