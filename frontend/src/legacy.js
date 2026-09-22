import { formatTitleForOverlay } from './titleOverlay.js';
import {
  loadTitleStyleMeta, defaultsFor, baseSizeFor, emScaleOf, previewVars,
  rememberStyle, recallStyle, pickStyle,
} from './titleStyle.js';
import {
  colorDefaults, parseColorGrade, pickColorGrade, previewFilter,
} from './colorGrade.js';
import { GRADES, GRADE_HINT, gradeLabel } from './clipGrades.js';
import {
  devHeaders, initQuotaForm, quotaBlock, quotaRefusal, refreshQuota,
} from './quotaForm.js';
import { loadAccount } from './useAccount.js';
import { errorText } from './components/auth/messages.js';
import {
  RESEND_COOLDOWN, requestResend, resendButtonLabel, resendResultText,
} from './resendMail.js';
import { submitJob } from './jobRequests.js';
import { forceDownload } from './download.js';

/* Оформление заголовка: умолчания приходят с сервера один раз за страницу,
   а состояние ручек живёт по карточке — клипы одного прогона можно оформить
   по-разному. */
let titleStyleMeta = null;
const titleStyles = new Map();
const colorGrades = new Map();
const framingStates = new Map();
const CLIP_STORE = new Map();


let clipClickHandlers = null; // обработчики клика по карточкам клипов, см. конец initLegacy
let clipInputHandlers = null;
let cropPointerHandlers = null;
let clipKeydownHandlers = null;
let clipChangeHandlers = null;
let railHoverHandlers = null;
let clipTimeupdateHandler = null;
let clipPauseHandler = null;
let stageCloseHandler = null; // уборка после закрытия окна результатов
let devModeHandler = null;    // слушатель peakclip:devmode из шапки, см. setDevMode

export function initLegacy() {
  const translations = (typeof window !== 'undefined' && window.translations) ? window.translations : {};
  // Умолчания и границы ручек оформления заголовка. Если сервер не ответил,
  // карточки просто останутся без ручек — название и прожиг работают и так.
  loadTitleStyleMeta().then(meta => { titleStyleMeta = meta; });
  const STAGE_ORDER = ['resolving','scanning','scoring','refining','moments','cutting','done'];
let poller = null;
let pollFails = 0;       // подряд идущие неудачные опросы, см. pollJob
let lastLiveStage = null; // последний непровальный этап, для подсветки места сбоя
let LAST_BURN = false;   // что просили в последнем запуске, для проверки результата
let CURRENT_JOB = null;
/* Журнал прогона приходит кусками. Раньше сервер слал его целиком в каждом
   ответе, а опрос идёт раз в 1.2 с: к концу прогона это сотни килобайт на
   каждый опрос. Теперь клиент говорит, сколько строк уже получил. */
let LOG_LINES = [];
let LOG_AT = 0;
let CURRENT_RUN_ID = null;
let LAST_VERTICAL = 'off'; // и какой формат — блок результатов сверяет с тем, что вышло
let RENDERED_CLIPS = 0;   // сколько клипов уже показано: список перерисовывается
                          // только когда появился новый, а не на каждый опрос
let jobClock = null;      // интервал часов прогона
let jobStartedAt = 0;

/* Сцена — окно с одной карточкой. Порядок ключей повторяет порядок дека, и
   листание ‹ › работает по нему, а не по DOM: карточки лежат в #clipsList все
   сразу, просто скрыты, и «следующая в дереве» и «следующая в деке» — разные
   вещи, как только появляются заголовки групп. */
let STAGE_KEYS = [];      // ключи карточек в порядке дека
let STAGE_KEY = null;     // какая карточка сейчас на сцене

/* Сколько идёт прогон. Нарезка часового стрима — это минуты ожидания, и по
   одному проценту непонятно, сколько уже потрачено: сканирование чата может
   стоять на 40% и десять секунд, и три минуты. Время отсчитывается от ответа
   сервера на создание задачи, а не от нажатия кнопки: до ответа задачи ещё
   нет, и мерить было бы нечего. */
function humanElapsed(ms) {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), sec = total % 60;
  const mm = h ? String(m).padStart(2, '0') : String(m);
  return (h ? h + ':' : '') + mm + ':' + String(sec).padStart(2, '0');
}

function tickJobClock() {
  $('stageTime').textContent = humanElapsed(Date.now() - jobStartedAt);
}

function startJobClock() {
  jobStartedAt = Date.now();
  tickJobClock();
  clearInterval(jobClock);
  jobClock = setInterval(tickJobClock, 1000);
}

/* Останавливаем на любом исходе — готово, ошибка, отмена — но последнее
   значение оставляем на экране: сколько прогон занял, это и есть результат. */
function stopJobClock() {
  clearInterval(jobClock);
  jobClock = null;
  if (jobStartedAt) tickJobClock();
}

function $(id) { return document.getElementById(id); }
function show(id) { $(id).classList.remove('hidden'); }
function hide(id) { $(id).classList.add('hidden'); }

const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function showBanner(text) {
  const b = $('banner');
  b.classList.remove('hidden');
  b.textContent = text;
}
function clearBanner() { $('banner').classList.add('hidden'); }

/* Отказ запуска — рядом с кнопкой «Нарезать», а не плашкой в начале раздела:
   кнопка внизу длинной формы, и верхнюю плашку после нажатия никто не видел.
   Общая плашка остаётся для сообщений о странице в целом. */
function showStartError(text, { resend = false } = {}) {
  const el = $('startError');
  if (!el) { showBanner(text); return; }
  el.textContent = text;
  if (resend) attachResendButton(el);
  el.classList.remove('hidden');
}

/* «Отправить письмо ещё раз» прямо в отказе запуска.

   Человек с неподтверждённым адресом узнаёт об этом именно здесь — нажав
   «Нарезать». Отправлять его после этого искать плашку вверху страницы, а то
   и в почту за письмом, которого нет, — лишний круг: кнопка стоит там же, где
   отказ. Запрос, минутная пауза и тексты — общие с React-плашкой
   (resendMail.js), чтобы два места не разошлись в словах. */
let resendCountdown = null;

function attachResendButton(el) {
  const row = document.createElement('span');
  row.className = 'resend run-error__resend';
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'resend__btn';
  const note = document.createElement('span');
  note.className = 'resend__note';
  note.setAttribute('role', 'status');

  const label = (state) => { btn.textContent = resendButtonLabel(tk, state); };
  label({ sending: false, wait: 0 });

  btn.addEventListener('click', async () => {
    btn.disabled = true;
    note.textContent = '';
    label({ sending: true, wait: 0 });
    const outcome = await requestResend();
    note.textContent = resendResultText(tk, outcome);
    if (outcome.ok || outcome.error === 'rate_limited') {
      let left = RESEND_COOLDOWN;
      label({ sending: false, wait: left });
      clearInterval(resendCountdown);
      resendCountdown = setInterval(() => {
        left -= 1;
        if (left > 0) { label({ sending: false, wait: left }); return; }
        clearInterval(resendCountdown);
        btn.disabled = false;
        label({ sending: false, wait: 0 });
      }, 1000);
    } else {
      btn.disabled = false;
      label({ sending: false, wait: 0 });
    }
  });

  row.append(btn, note);
  el.append(row);
}
function clearStartError() {
  const el = $('startError');
  if (el) el.classList.add('hidden');
}

// Scrolling the page over a focused number field would otherwise silently
// change the value under the cursor.
document.querySelectorAll('input[type=number]').forEach(el => {
  el.addEventListener('wheel', e => { if (document.activeElement === el) el.blur(); });
});

/* ---------------- Пульт параметров ----------------
   Каждый контрол сразу показывает последствие выбора: полоски = сколько
   клипов, лента = что выбрасываем из стрима, превью = как ляжет текст.
   Значения по-прежнему живут в тех же полях, что уходят в /api/jobs. */
let ASR_OK = true;   // уточняется /api/health при загрузке страницы
let LOCAL_ML_OK = null;  // null — health ещё не ответил, вариант пока не блокируем
let DEV_MODE = false;    // режим разработчика: переключатель в шапке, см. setDevMode

// Numbers here MUST match what the preset cards advertise in i18n.js
// (preset_1_m/preset_2_m/preset_3_m, all 7 locales agree: 3×45с·9:16,
// 5×90с·16:9, 10×60с·9:16) — they had drifted apart, so a click visibly
// did nothing when a field already happened to sit at the old value.
const PRESETS = {
  shorts:  {top:3, maxDuration:45, ignoreStart:300, ignoreEnd:0, delay:15,
            vertical:'blur', subtitleStyle:'minimal_pop', burnSubs:true, cutQuality:'deep'},
  classic: {top:5, maxDuration:90, ignoreStart:300, ignoreEnd:0, delay:15,
            vertical:'off', subtitleStyle:'tiktok_classic', burnSubs:false, cutQuality:'deep'},
  quick:   {top:10, maxDuration:60, ignoreStart:300, ignoreEnd:0, delay:15,
            vertical:'blur', subtitleStyle:'tiktok_classic', burnSubs:true, cutQuality:'deep'},
};

function radioValue(name) {
  const el = document.querySelector(`input[name="${name}"]:checked`);
  return el ? el.value : '';
}
function setRadio(name, value) {
  const el = document.querySelector(`input[name="${name}"][value="${value}"]`);
  if (el) el.checked = true;
}
function clampField(el) {
  const min = el.min === '' ? -Infinity : +el.min;
  const max = el.max === '' ? Infinity : +el.max;
  el.value = Math.min(max, Math.max(min, Math.round(+el.value || 0)));
}
function humanSeconds(s) {
  if (s < 60) return s + ' ' + tk('js_sec');
  const m = Math.floor(s / 60), r = s % 60;
  return r ? `${m} ${tk('js_min')} ${r} ${tk('js_sec')}` : `${m} ${tk('js_min')}`;
}

function renderStudio() {
  syncPool(false);
  // «Двумя способами» режет до 2×N клипов: и полоски, и итоговая длина
  // считают худший случай, когда топы чата и модели не совпали ни разу.
  const n = rerankerValue() === 'local_ml' ? 2 * (+$('top').value || 0) : (+$('top').value || 0);
  $('tally').innerHTML = '<i></i>'.repeat(Math.max(0, Math.min(n, 20)));

  const len = +$('maxDuration').value || 0;
  $('lenFill').style.width = Math.min(100, (len / 180) * 100) + '%';
  $('lenMetric').textContent = len <= 60
    ? `${humanSeconds(len)}${tk('js_len_shorts')}`
    : `${humanSeconds(len)}${tk('js_len_youtube')}`;

  // Лента показывает пропорции: сколько стрима вообще не смотрим.
  //
  // Шкала корневая, а не линейная. Линейная с полом в 4% рисовала одинаково
  // всё от 30 до 288 секунд, и первые десять нажатий «+30» не двигали ничего.
  // Заметно это было только справа: слева по умолчанию уже 300 с, то есть за
  // полом, а справа отсчёт идёт с нуля. Хвост линейная шкала тоже теряла —
  // выше 2736 с всё упиралось в потолок, хотя вводить можно до 7200.
  //
  // Корень растягивает начало шкалы и поджимает конец: первый шаг даёт ~2.5%
  // вместо нуля, а потолок достигается ровно на максимуме поля ввода. Это
  // схема, а не измерение — настоящей длины стрима мы на этом экране ещё не
  // знаем, поэтому видимость каждого шага важнее точности долей.
  const st = +$('ignoreStart').value || 0, en = +$('ignoreEnd').value || 0;
  const STRIP_REF = 7200, STRIP_MAX_PCT = 38, STRIP_MIN_PCT = 2;
  const cut = v => (v > 0
    ? Math.min(STRIP_MAX_PCT,
               Math.max(STRIP_MIN_PCT, STRIP_MAX_PCT * Math.sqrt(v / STRIP_REF)))
    : 0) + '%';
  $('stripStart').style.width = cut(st);
  $('stripStart').classList.toggle('is-zero', !st);
  $('stripEnd').classList.toggle('is-zero', !en);
  $('stripEnd').style.width = cut(en);
  $('stripTagA').textContent = st ? humanSeconds(st) : tk('js_strip_start');
  $('stripTagB').textContent = en ? humanSeconds(en) : tk('js_strip_end');
  $('stripTagA').classList.toggle('is-zero', !st);
  $('stripTagB').classList.toggle('is-zero', !en);
  $('totalMetric').textContent = `${tk('js_total_up_to')}${humanSeconds(n * len)}${tk('js_ready_video')}`;

  const d = +$('delay').value || 0;
  $('delayBubble').textContent = d + ' ' + tk('js_sec');
  $('delayBubble').style.left = `calc(${(d / 60) * 100}% + ${13 - (d / 60) * 26}px)`;

  // Стиль субтитров влияет на картинку только при вшивании — говорим об этом
  // рядом с самими карточками, а не сноской внизу формы.
  const burn = $('burnSubs').checked;
  $('substyles').classList.toggle('is-off', !burn);
  $('subNote').textContent = burn
    ? tk('js_note_sub_burn')
    : 'Стиль применится, только если включить вшивание выше. Сейчас субтитры ' +
      'сохранятся файлом .ass рядом с клипом.';

  document.querySelectorAll('.preset').forEach(btn => {
    const p = PRESETS[btn.dataset.preset];
    const on = !!p && Object.entries(p).every(([k, v]) =>
      typeof v === 'boolean' ? $(k).checked === v
        : (k === 'vertical' || k === 'subtitleStyle' || k === 'cutQuality') ? radioValue(k) === v
        : +$(k).value === v);
    btn.classList.toggle('is-on', on);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  });

  updateResHint();
  renderSeqTimeline();
}

/* ---------------- Метод отбора моментов ----------------
   Человек выбирает метод карточкой (name=method), а в /api/jobs уходит
   реранкер. Они совпадают во всём, кроме одного служебного случая: в режиме
   разработчика «Умный отбор» можно нарезать сразу двумя способами — это
   реранкер local_ml (топ чата ∪ топ модели, две группы в результатах). */
const LOCAL_ML_MODES = ['local_ml', 'local_ml_only'];
const DEV_ONLY_METHODS = ['heuristic', 'ollama'];
const DEFAULT_POOL = 20;
const DEV_MODE_KEY = 'peakclip_dev_mode';
// Что случилось + почему + что теперь: выбор поменялся не по клику человека,
// и без объяснения это выглядело бы как сбой формы.
const METHOD_FALLBACK_NOTE = {
  heuristic: 'Проверочная формула скрыта вместе с режимом разработчика — ' +
             'выбран отбор по реакции чата.',
  local_ml_only: 'Умный отбор сейчас недоступен: в этой установке нет обученной модели. ' +
                 'Выбран отбор по реакции чата.',
  ollama: 'AI-редактор скрыт вместе с режимом разработчика — выбран отбор по реакции чата.',
};

function rerankerValue() {
  // На YouTube карточка метода скрыта: выбор, которого не видно, не должен
  // менять прогон. Там и переставлять нечего — кандидатов ровно N.
  if (radioValue('platform') === 'youtube') return 'off';
  const method = radioValue('method') || 'off';
  if (method === 'local_ml_only' && DEV_MODE && $('dualCut').checked) return 'local_ml';
  return method;
}

// Пул должен быть заметно шире числа клипов (иначе методу почти нечего
// пересортировывать), но не бесконечным: для ML каждый кандидат — отдельный
// анализ медиа. 2–10× — тот же диапазон, что проверяет бэкенд; нижняя
// граница 5 — минимум, который принимает /api/jobs.
function poolBounds(reranker, top) {
  return LOCAL_ML_MODES.includes(reranker)
    ? [Math.max(5, 2 * top), 10 * top]
    : [Math.max(5, top), 200];
}
// Тщательность умного отбора: из скольких всплесков на один клип выбирает
// модель. Все ступени внутри 2–10×, которые принимает бэкенд.
const ML_DEPTH = { fast: 4, standard: 6, max: 8 };
function mlDepthFactor() {
  return ML_DEPTH[radioValue('mlDepth')] || ML_DEPTH.standard;
}
function autoPool(reranker, top) {
  return LOCAL_ML_MODES.includes(reranker)
    ? Math.max(5, mlDepthFactor() * top)
    : Math.max(DEFAULT_POOL, top);
}

/* Вне режима разработчика пул всегда считается сам — поля и не видно. В
   режиме разработчика число ручное: его только держим в границах (и не
   трогаем, пока человек его печатает), а сбрасываем к расчётному при смене
   метода, где у пула другой смысл и другие границы. */
function syncPool(reset) {
  const reranker = rerankerValue();
  const top = Math.max(1, +$('top').value || 1);
  const [min, max] = poolBounds(reranker, top);
  const pool = $('candidateCount');
  pool.min = min;
  pool.max = max;
  if (!DEV_MODE || reset) pool.value = autoPool(reranker, top);
  else if (document.activeElement !== pool) clampField(pool);

  const isMl = LOCAL_ML_MODES.includes(reranker);
  $('candidateCountHint').textContent = isMl
    ? `Для «Умного отбора» — от ${min} до ${max} (2–10× числа клипов). «Тщательность» ` +
      `ставит ×${mlDepthFactor()} = ${autoPool(reranker, top)}; здесь можно задать любое число ` +
      'в границах — до следующей смены метода или тщательности.'
    : `Столько самых громких всплесков метод пересматривает, прежде чем оставить ${top}. ` +
      'Для отбора по реакции чата на результат почти не влияет — берутся первые N.';
}

function methodAvailable(value) {
  if (LOCAL_ML_MODES.includes(value)) return LOCAL_ML_OK !== false;
  if (DEV_ONLY_METHODS.includes(value)) return DEV_MODE;
  return true;
}

function noteMethod(text) {
  $('methodNote').textContent = text || '';
  $('methodNote').classList.toggle('hidden', !text);
}

function syncMethod(resetPool = false) {
  // Выбранный вариант мог исчезнуть: выключили режим разработчика, health
  // сообщил, что модели нет, или Ollama не запущен. Молча отправлять то, чего
  // больше не видно, нельзя — откатываемся к чату и говорим об этом рядом.
  const picked = radioValue('method') || 'off';
  if (!methodAvailable(picked)) {
    setRadio('method', 'off');
    noteMethod(METHOD_FALLBACK_NOTE[picked]);
    resetPool = true;
  }

  const mlOff = LOCAL_ML_OK === false;
  document.querySelector('input[name="method"][value="local_ml_only"]').disabled = mlOff;
  $('methodMl').classList.toggle('is-unavailable', mlOff);
  $('methodMlWhy').classList.toggle('hidden', !mlOff);

  // Тщательность есть только у умного отбора (в том числе «двумя способами»).
  $('depthBox').classList.toggle('hidden', !LOCAL_ML_MODES.includes(rerankerValue()));

  // «Двумя способами» сравнивает чат с моделью — без модели сравнивать не с чем.
  const dualOk = radioValue('method') === 'local_ml_only';
  $('dualCut').disabled = !dualOk;
  $('dualCutTgl').classList.toggle('is-idle', !dualOk);

  // Лор (кэш фактов из публичных Telegram-каналов) читает только AI-редактор —
  // в остальных методах кнопка ничего не даёт, поэтому не видна.
  $('loreLine').classList.toggle('hidden', rerankerValue() !== 'ollama');

  syncPool(resetPool);
  renderStudio();
}

/* Переключатель режима живёт в шапке (DevModeToggle.jsx): он хранит выбор,
   ставит body.is-dev, по которому CSS показывает служебное, и сообщает о
   смене событием. Форме остаётся пересчитать метод: выбранный служебный
   вариант при выключении режима откатывается к чату. */
function setDevMode(on) {
  DEV_MODE = on;
  syncMethod();
}
function storedDevMode() {
  try { return localStorage.getItem(DEV_MODE_KEY) === '1'; } catch (e) { return false; }
}
// initLegacy запускается при каждом заходе на главную, а window живёт дольше:
// старый слушатель снимаем, а на других страницах (формы нет) новый молчит.
if (devModeHandler) window.removeEventListener('peakclip:devmode', devModeHandler);
devModeHandler = e => {
  if (document.getElementById('methodList')) setDevMode(!!(e.detail && e.detail.on));
};
window.addEventListener('peakclip:devmode', devModeHandler);

document.querySelectorAll('input[name="method"]').forEach(radio => {
  radio.addEventListener('change', () => { noteMethod(''); syncMethod(true); });
});
$('dualCut').addEventListener('change', () => syncMethod(true));
document.querySelectorAll('input[name="mlDepth"]').forEach(radio => {
  radio.addEventListener('change', () => syncMethod(true));
});

/* Описание каждой ступени качества живёт в её собственном сегменте и
   раскрывается под ним (CSS: наведение, фокус, выбор) — отдельной выноски
   под рядом больше нет. Здесь только подставляем текст: на YouTube у 1080p
   своя формулировка (совет «берите для YouTube» там читается странно), и
   data-i18n переставляется вместе с текстом, чтобы смена языка переводила
   описание сама. */
function updateResHint() {
  const lang = localStorage.getItem('ui_lang') || 'ru';
  const tr = Object.assign({}, translations['ru'], translations['en'], translations[lang] || {});
  const platformSuffix = radioValue('platform') === 'youtube' ? '_youtube' : '';
  document.querySelectorAll('#resOpts .seg__more-txt').forEach(el => {
    const base = el.dataset.base;
    const key = tr['hint_res_' + base + platformSuffix] ? 'hint_res_' + base + platformSuffix
                                                         : 'hint_res_' + base;
    el.setAttribute('data-i18n', key);
    el.textContent = tr[key] || '';
  });
}

function applyPreset(name) {
  const p = PRESETS[name];
  if (!p) return;
  Object.entries(p).forEach(([k, v]) => {
    if (k === 'vertical' || k === 'subtitleStyle' || k === 'cutQuality') setRadio(k, v);
    else if (typeof v === 'boolean') $(k).checked = v;
    else $(k).value = v;
  });
  // Пресет не должен включать то, чего в этой сборке физически нет.
  if (!ASR_OK) { $('burnSubs').checked = false; }
  // Пресет решает весь блок «Как будет выглядеть» одним кликом — прогрессивные
  // гейты внутри него тут ни при чём, открываем сразу целиком, иначе значения
  // выставлены, а группы, где они видны, остаются скрытыми. «Точность
  // нарезки» — исключение: на YouTube она ни на что не влияет и не
  // показывается вовсе (см. переключатель платформы).
  const groupsToReveal = radioValue('platform') === 'youtube'
    ? ['formatGroup', 'subsGroup'] : ['qualityGroup', 'formatGroup', 'subsGroup'];
  groupsToReveal.forEach(id => $(id).classList.remove('hidden'));
  renderStudio();
}

document.querySelectorAll('.stepper__btn').forEach(btn => {
  btn.addEventListener('click', () => {
    const el = $(btn.dataset.target);
    if (el.disabled) return;
    el.value = (+el.value || 0) + (+btn.dataset.step);
    clampField(el);
    renderStudio();
  });
});
['top', 'candidateCount', 'maxDuration', 'ignoreStart', 'ignoreEnd'].forEach(id => {
  $(id).addEventListener('input', renderStudio);
  $(id).addEventListener('change', () => { clampField($(id)); renderStudio(); });
});
$('delay').addEventListener('input', renderStudio);
document.querySelectorAll('input[name=vertical], input[name=subtitleStyle], input[name=resolution], input[name=cutQuality]')
  .forEach(el => el.addEventListener('change', renderStudio));

/* «Как будет выглядеть» раскрывается по шагу за реальный выбор, а не всё
   сразу: четыре решения подряд (качество видео → точность нарезки → формат
   кадра → субтитры) на одном экране — то самое нагромождение, из-за
   которого терялись в форме. Ни одна карточка не подсвечена дефолтом —
   если бы что-то уже "горело зелёным", казалось бы, что выбор уже сделан
   за человека, и было непонятно, что вообще нужно нажать. Следующая группа
   открывается по `change` радио этой группы: раз ничего не выбрано заранее,
   первый же клик — это настоящий выбор, а не переклик по уже стоящей галке.
   Само значение подставится страховкой при отправке (см. startJob), если
   человек остановится на середине цепочки и всё равно нажмёт «Запустить». */
$('resOpts').querySelectorAll('input[type=radio]').forEach(radio => {
  radio.addEventListener('change', () => {
    // На YouTube «Точность нарезки» ни на что не влияет и вообще не
    // показывается (см. переключатель платформы) — выбор качества видео
    // ведёт сразу к формату кадра, минуя эту группу.
    const nextId = radioValue('platform') === 'youtube' ? 'formatGroup' : 'qualityGroup';
    $(nextId).classList.remove('hidden');
  });
});
[['qualityOpts', 'formatGroup'], ['vertOpts', 'subsGroup']]
  .forEach(([fromId, toId]) => {
    $(fromId).querySelectorAll('input[type=radio]').forEach(radio => {
      radio.addEventListener('change', () => $(toId).classList.remove('hidden'));
    });
  });

window.updateDynamicI18n = function() {
  /* Смену языка объявляет весь сайт: Layout зовёт setLanguage на каждом
     переходе между страницами. А форма запуска живёт только на главной, и
     renderStudio читает её поля напрямую ($('top').value). Без этой проверки
     переход на «Историю» или в профиль валил ВСЁ приложение: ошибка летела
     из эффекта React, дерево размонтировалось, человек видел чёрный экран.
     Полная перезагрузка при этом помогала — обработчик регистрирует этот же
     файл, и до загрузки главной его просто нет. */
  if (!document.getElementById('top')) return;
  renderStudio();
  updateResHint();
};
/* Распознавание речи всегда включено — это основа качественной нарезки
   (субтитры, названия по реплике, рез по фразам), выключать его незачем.
   Единственный случай, когда его не будет: сборка без faster-whisper. */
function noteSubs(html) {
  const el = $('subsWarn');
  el.innerHTML = html;   // только статические строки, без пользовательского ввода
  el.classList.remove('hidden');
}
function lockSubtitles() {
  $('burnSubs').checked = false;
  $('burnSubs').disabled = true;
  document.querySelectorAll('input[name=subtitleStyle]').forEach(el => { el.disabled = true; });
  noteSubs('Распознавание речи не установлено в этой сборке, поэтому субтитров не будет ни ' +
           'файлом, ни в кадре.<br>Docker: пересоберите образ через <code>docker compose up --build</code>.<br>' +
           'Локально: <code>py -m pip install faster-whisper</code>.');
  renderStudio();
}

$('burnSubs').addEventListener('change', renderStudio);
/* ---------------- Переключатель языка ----------------
   Флаги нарисованы, а не взяты эмодзи: на Windows системный шрифт не имеет
   цветных флагов и подставляет буквенные пары вместо картинки. SVG заодно
   ложится в ту же плоскую графику, что и вся страница. */
const LANG_FLAGS = {
  en: `<svg width="20" height="14" viewBox="0 0 20 14" aria-hidden="true">
         <rect width="20" height="14" fill="#012169"/>
         <path d="M0 0l20 14M20 0L0 14" stroke="#fff" stroke-width="3"/>
         <path d="M0 0l20 14M20 0L0 14" stroke="#c8102e" stroke-width="1.4"/>
         <path d="M10 0v14M0 7h20" stroke="#fff" stroke-width="4.4"/>
         <path d="M10 0v14M0 7h20" stroke="#c8102e" stroke-width="2.4"/>
         <rect x=".5" y=".5" width="19" height="13" fill="none" stroke="rgba(244,241,234,.3)"/>
       </svg>`,
  de: `<svg width="20" height="14" viewBox="0 0 20 14" aria-hidden="true">
         <rect width="20" height="4.67" fill="#111"/><rect y="4.67" width="20" height="4.66" fill="#dd0000"/>
         <rect y="9.33" width="20" height="4.67" fill="#ffce00"/>
         <rect x=".5" y=".5" width="19" height="13" fill="none" stroke="rgba(244,241,234,.3)"/>
       </svg>`,
  es: `<svg width="20" height="14" viewBox="0 0 20 14" aria-hidden="true">
         <rect width="20" height="3.5" fill="#aa151b"/><rect y="3.5" width="20" height="7" fill="#f1bf00"/>
         <rect y="10.5" width="20" height="3.5" fill="#aa151b"/>
         <rect x=".5" y=".5" width="19" height="13" fill="none" stroke="rgba(244,241,234,.3)"/>
       </svg>`,
  fr: `<svg width="20" height="14" viewBox="0 0 20 14" aria-hidden="true">
         <rect width="6.67" height="14" fill="#002395"/><rect x="6.67" width="6.66" height="14" fill="#fff"/>
         <rect x="13.33" width="6.67" height="14" fill="#ed2939"/>
         <rect x=".5" y=".5" width="19" height="13" fill="none" stroke="rgba(244,241,234,.3)"/>
       </svg>`,
  pl: `<svg width="20" height="14" viewBox="0 0 20 14" aria-hidden="true">
         <rect width="20" height="7" fill="#fff"/><rect y="7" width="20" height="7" fill="#dc143c"/>
         <rect x=".5" y=".5" width="19" height="13" fill="none" stroke="rgba(244,241,234,.3)"/>
       </svg>`,
  ru: `<svg width="20" height="14" viewBox="0 0 20 14" aria-hidden="true">
         <rect width="20" height="4.67" fill="#fff"/><rect y="4.67" width="20" height="4.66" fill="#0039a6"/>
         <rect y="9.33" width="20" height="4.67" fill="#d52b1e"/>
         <rect x=".5" y=".5" width="19" height="13" fill="none" stroke="rgba(244,241,234,.3)"/>
       </svg>`,
  uk: `<svg width="20" height="14" viewBox="0 0 20 14" aria-hidden="true">
         <rect width="20" height="7" fill="#0057b7"/><rect y="7" width="20" height="7" fill="#ffd700"/>
         <rect x=".5" y=".5" width="19" height="13" fill="none" stroke="rgba(244,241,234,.3)"/>
       </svg>`,
};
const LANGS = [
  { code: 'en', name: 'English' },
  { code: 'de', name: 'Deutsch' },
  { code: 'es', name: 'Español' },
  { code: 'fr', name: 'Français' },
  { code: 'pl', name: 'Polski' },
  { code: 'ru', name: 'Русский' },
  { code: 'uk', name: 'Українська' },
];

function renderLangSel(active) {
  $('langFlag').innerHTML = LANG_FLAGS[active] || LANG_FLAGS.ru;
  $('langCode').textContent = active.toUpperCase();
  $('langList').innerHTML = LANGS.map(l => `
    <li class="langsel__opt" role="option" tabindex="-1" data-lang="${l.code}"
        aria-selected="${l.code === active}">${LANG_FLAGS[l.code]}<span>${l.name}</span></li>`).join('');
}

// Фокус внутрь списка переносим только при открытии с клавиатуры: при клике
// мышью кольцо фокуса выглядит как лишняя рамка поверх и без того выделенного
// пункта, а клавиатурному пользователю оно, наоборот, необходимо.
let langByKeyboard = false;
document.addEventListener('keydown', () => { langByKeyboard = true; }, true);
document.addEventListener('pointerdown', () => { langByKeyboard = false; }, true);

function openLangList(open, focusInside = langByKeyboard) {
  $('langList').hidden = !open;
  $('langBtn').setAttribute('aria-expanded', open ? 'true' : 'false');
  if (open && focusInside) {
    const sel = $('langList').querySelector('[aria-selected="true"]') || $('langList').firstElementChild;
    if (sel) sel.focus();
  }
}

function pickLang(code) {
  setLanguage(code);          // из i18n.js: пишет localStorage и переводит страницу
  renderLangSel(code);
  openLangList(false);
  $('langBtn').focus();
}

if ($('langsel')) {
  renderLangSel(localStorage.getItem('ui_lang') || 'ru');

  $('langBtn').addEventListener('click', () =>
    openLangList($('langList').hidden));

  // Стрелка вниз с кнопки открывает список и сразу ведёт в него, даже если
  // список до этого открыли мышью.
  $('langBtn').addEventListener('keydown', e => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      openLangList(true, true);
    }
  });

  $('langList').addEventListener('click', e => {
    const opt = e.target.closest('.langsel__opt');
    if (opt) pickLang(opt.dataset.lang);
  });

  // Клавиатура: стрелки водят по списку, Enter выбирает, Esc возвращает к кнопке.
  $('langList').addEventListener('keydown', e => {
    const opts = [...$('langList').children];
    const i = opts.indexOf(document.activeElement);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const next = e.key === 'ArrowDown' ? (i + 1) % opts.length : (i - 1 + opts.length) % opts.length;
      opts[next].focus();
    } else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      if (i >= 0) pickLang(opts[i].dataset.lang);
    } else if (e.key === 'Escape') {
      openLangList(false);
      $('langBtn').focus();
    }
  });

  document.addEventListener('click', e => {
    if (!$('langsel').contains(e.target)) openLangList(false);
  });
}

/* ---------------- Живое превью субтитров ----------------
   Одна и та же фраза бежит по всем трём карточкам, каждая — своей механикой,
   ровно как её собрал бы subtitles.py: окно по MaxWords, активное слово в
   HighlightColour. Смысл движения ровно один: показать, что получится в
   кадре, до того как человек потратит десять минут на прогон.
   Крутится только пока карточки на экране и вкладка активна. */
if (!window.SUB_DEMO_WORDS_DEFINED) {
  window.SUB_DEMO_WORDS_DEFINED = true;
  Object.defineProperty(window, 'SUB_DEMO_WORDS', {
    configurable: true,
    get: function() {
      const tr = ((typeof window !== 'undefined' && window.translations) || {})[localStorage.getItem('ui_lang') || 'ru'] || {};
      return (tr['js_demo_words'] || 'нет ты видел что он сделал').split(' ');
    }
  });
}
const SUB_DEMO_STEP = 420;      // мс на слово, примерно темп живой речи
const SUB_DEMO_HOLD = 2;        // шаги паузы между повторами: фраза догорает
const SUB_MAX_WORDS = { tiktok_classic: 3, minimal_pop: 1, neon_drop: 3 };

const subDemo = {
  lines: [...document.querySelectorAll('.subprev__line')],
  timer: null,
  step: 0,
};

function renderSubDemo(step) {
  const total = SUB_DEMO_WORDS.length;
  subDemo.lines.forEach(line => {
    const size = SUB_MAX_WORDS[line.dataset.prev] || 3;
    if (step >= total) {
      // Пауза перед повтором. Не гасим карточку в ноль: пустой прямоугольник
      // на полторы секунды читается как сломанный, а не как конец фразы.
      line.classList.add('is-idle');
      [...line.children].forEach(el => el.classList.remove('is-hot'));
      return;
    }
    line.classList.remove('is-idle');
    const chunk = Math.floor(step / size) * size;

    // Слова пересобираются только при смене окна. Если дёргать innerHTML на
    // каждом шаге, css-переходы не успевают примениться к новым узлам и
    // подсветка скачет вместо того, чтобы перетекать.
    if (line.dataset.chunk !== String(chunk)) {
      line.dataset.chunk = String(chunk);
      line.innerHTML = SUB_DEMO_WORDS.slice(chunk, chunk + size)
        .map(w => `<span class="subprev__w">${w}</span>`).join('');
      line.classList.remove('is-fresh');
      void line.offsetWidth;                   // рестарт анимации появления
      line.classList.add('is-fresh');
    }
    [...line.children].forEach((el, i) => el.classList.toggle('is-hot', chunk + i === step));
  });
}

function startSubDemo() {
  if (subDemo.timer || !subDemo.lines.length) return;
  subDemo.timer = setInterval(() => {
    subDemo.step = (subDemo.step + 1) % (SUB_DEMO_WORDS.length + SUB_DEMO_HOLD);
    renderSubDemo(subDemo.step);
  }, SUB_DEMO_STEP);
}

function stopSubDemo() {
  clearInterval(subDemo.timer);
  subDemo.timer = null;
}

if (subDemo.lines.length) {
  if (REDUCED) {
    // Просили не двигать — показываем один осмысленный кадр вместо цикла.
    renderSubDemo(4);
  } else {
    renderSubDemo(0);
    const holder = $('substyles');
    if ('IntersectionObserver' in window) {
      new IntersectionObserver(entries => {
        entries.forEach(e => (e.isIntersecting ? startSubDemo() : stopSubDemo()));
      }, { threshold: 0.25 }).observe(holder);
    } else {
      startSubDemo();
    }
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) stopSubDemo();
      else if (holder.getBoundingClientRect().top < window.innerHeight) startSubDemo();
    });
  }
}

document.querySelectorAll('.preset')
  .forEach(b => b.addEventListener('click', () => applyPreset(b.dataset.preset)));

$('refreshLore').addEventListener('click', async () => {
  const button = $('refreshLore');
  button.disabled = true;
  $('loreStatus').textContent = 'Лор: обновляю публичные источники…';
  try {
    const response = await fetch('/api/lore/refresh', {method:'POST'});
    const data = await response.json();
    $('loreStatus').textContent = `Лор: ${data.post_count || 0} постов, ${data.fact_count || 0} фактов`;
  } catch (e) {
    $('loreStatus').textContent = 'Лор: обновление не удалось, старый кэш сохранён';
  } finally { button.disabled = false; }
});

// Вставил ссылку и нажал Enter — самый частый способ запустить, а формы здесь
// нет, поэтому вешаем руками. Ctrl+Enter работает из любого поля панели.
$('url').addEventListener('keydown', e => {
  if (e.key === 'Enter' && !$('startBtn').disabled) { e.preventDefault(); startJob(); }
});
$('form-section').addEventListener('keydown', e => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !$('startBtn').disabled) {
    e.preventDefault();
    startJob();
  }
});

setDevMode(storedDevMode());

// Landing sections fade in once as they scroll into view. A plain scroll
// check (not IntersectionObserver) is deliberate: the fade must never be the
// reason a block stays invisible, and this reveals on every scroll/resize
// tick regardless of observer quirks in embedded or backgrounded views.
(function reveals() {
  const items = [...document.querySelectorAll('.reveal')];
  if (REDUCED) { items.forEach(el => el.classList.add('in')); return; }

  let queued = false;
  function check() {
    queued = false;
    for (let i = items.length - 1; i >= 0; i--) {
      if (items[i].getBoundingClientRect().top < window.innerHeight * 0.92) {
        items[i].classList.add('in');
        items.splice(i, 1);
      }
    }
    if (!items.length) {
      window.removeEventListener('scroll', onTick);
      window.removeEventListener('resize', onTick);
    }
  }
  function onTick() { if (!queued) { queued = true; requestAnimationFrame(check); } }

  window.addEventListener('scroll', onTick, { passive: true });
  window.addEventListener('resize', onTick);
  check();
})();

(function initFormLogic() {
  const modeRadios = document.querySelectorAll('input[name="mode"]');
  const seqTimelineBlock = document.getElementById('seqTimelineBlock');
  const dynTgl = document.getElementById('dynTgl');
  if (modeRadios && seqTimelineBlock) {
    modeRadios.forEach(radio => {
      radio.addEventListener('change', () => {
        if (radio.checked && radio.value === 'sequential') {
          seqTimelineBlock.style.display = 'block';
          if (dynTgl) dynTgl.classList.remove('hidden');
          maybeFetchYoutubeInfo();
          renderSeqTimeline();
        } else if (radio.checked) {
          seqTimelineBlock.style.display = 'none';
          if (dynTgl) dynTgl.classList.add('hidden');
          seqPausePlayer();
        }
      });
    });
  }
})();

/* ---------------- Таймлайн режима «Подряд» ----------------
   Один источник истины — seqStartSeconds. Клик/драг по ленте, ручной ввод
   времени и степперы «Клипов за прогон» / «Максимум на клип» выше в форме
   все ведут к одной и той же перерисовке, так что оба способа ввода всегда
   показывают одно и то же — ни один не может отстать от другого. */
let seqVideo = { url: null, id: null, duration: null, heatmap: null };
let seqStartSeconds = 0;
let seqFetchToken = 0;

/* Полоса на ленте — это seqCursorSeconds, не seqStartSeconds напрямую: по
   умолчанию они совпадают (курсор стоит на точке старта), но пока плеер
   играет, курсор идёт вместе с ним, а сама точка старта (и сегменты, и
   сводка, и ручное поле) не дёргаются от каждого тика воспроизведения —
   она меняется только явным действием пользователя (клик по ленте/ввод/
   кнопка). Драг самой линии — тоже НЕ такое действие: перетаскивание за
   маркер двигает только курсор-превью (seqScrubbing), группа из 5 клипов
   остаётся на месте, пока её не переставят кликом по свободному месту ленты,
   вводом времени или кнопкой «Взять текущий момент». */
let seqCursorSeconds = 0;
let seqDragging = false;
let seqScrubbing = false;

function seqTr() {
  const lang = localStorage.getItem('ui_lang') || 'ru';
  return Object.assign({}, translations['ru'], translations['en'], translations[lang] || {});
}

function formatHMS(totalSeconds) {
  const s = Math.max(0, Math.round(totalSeconds || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  return [h, m, sec].map(v => String(v).padStart(2, '0')).join(':');
}

/* Принимает "чч:мм:сс", "мм:сс" или голое число секунд — как удобнее
   печатать, а не только канонический полный формат. */
function parseHMS(str) {
  const parts = String(str || '').trim().split(':').map(p => p.trim());
  if (!parts.length || parts.some(p => p === '' || isNaN(+p))) return null;
  let h = 0, m = 0, s = 0;
  if (parts.length === 1) { s = +parts[0]; }
  else if (parts.length === 2) { [m, s] = parts.map(Number); }
  else if (parts.length === 3) { [h, m, s] = parts.map(Number); }
  else return null;
  if (m >= 60 || s >= 60 || m < 0 || s < 0 || h < 0) return null;
  return h * 3600 + m * 60 + s;
}

function seqMaxDuration() {
  return seqVideo.duration || 36000;
}

function setSeqStart(seconds, { fromText = false } = {}) {
  seqStartSeconds = Math.max(0, Math.min(Math.round(seconds || 0), seqMaxDuration()));
  seqCursorSeconds = seqStartSeconds;
  $('seqStart').value = seqStartSeconds;
  if (!fromText) $('seqStartText').value = formatHMS(seqStartSeconds);
  renderSeqTimeline();
}

/* Двигает только полосу-курсор и её подпись — вызывается на каждый тик
   опроса плеера во время игры, поэтому НЕ трогает seqStartSeconds/сегменты/
   сводку (это было бы дорого и не нужно: точка старта не следует за
   плеером, только явные действия пользователя её меняют). */
function renderSeqCursor() {
  if (!seqVideo.duration) return;
  const pct = Math.max(0, Math.min(100, (seqCursorSeconds / seqMaxDuration()) * 100));
  const marker = $('seqMarker');
  const label = $('seqCursorTime');
  marker.style.left = pct + '%';
  marker.setAttribute('aria-valuenow', String(Math.round(seqCursorSeconds)));
  label.style.left = pct + '%';
  label.textContent = formatHMS(seqCursorSeconds);
  seqUpdateTickCollisions();
}

/* Курсор и статичные метки шкалы делят одну строку, поэтому время от времени
   зелёная подпись курсора встаёт ровно поверх серой — гасим ту метку, пока
   не разойдутся, а не сдвигаем что-то местами (место в ряду сохраняется,
   visibility, не display, чтобы соседи не прыгали). */
function seqUpdateTickCollisions() {
  const label = $('seqCursorTime');
  const cRect = label.getBoundingClientRect();
  const GAP = 6;
  Array.from($('seqTicks').children).forEach(span => {
    const r = span.getBoundingClientRect();
    const overlap = r.left < cRect.right + GAP && r.right > cRect.left - GAP;
    span.classList.toggle('is-covered', overlap);
  });
}

/* Heatmap рисуется один раз на видео (id меняется редко), а не на каждый
   чих — сегменты и маркер поверх неё двигаются от простых CSS-свойств. */
function renderSeqHeatmap() {
  const heat = $('seqHeat');
  const hm = seqVideo.heatmap;
  if (!hm || !hm.length || !seqVideo.duration) { heat.innerHTML = ''; return; }
  const dur = seqVideo.duration;
  const values = hm.map(p => +p.value || 0);
  const max = Math.max(...values, 1e-9);
  const min = Math.min(...values, 0);
  const range = (max - min) || 1;
  const W = 1000, H = 100, BASE = 96;
  let d = `M0,${BASE} `;
  hm.forEach(p => {
    const cx = ((+p.start_time + +p.end_time) / 2 / dur) * W;
    const norm = (((+p.value || 0) - min) / range);
    const y = BASE - norm * (BASE - 8);
    d += `L${cx.toFixed(1)},${y.toFixed(1)} `;
  });
  d += `L${W},${BASE} Z`;
  heat.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
    <path d="${d}" fill="rgba(61,169,252,.28)" stroke="#3da9fc" stroke-width="1.5" stroke-opacity=".85" vector-effect="non-scaling-stroke"/>
  </svg>`;
}

function renderSeqTicks() {
  const ticks = $('seqTicks');
  const dur = seqVideo.duration;
  if (!dur) { ticks.innerHTML = ''; return; }
  const STEPS = 6;
  ticks.innerHTML = '';
  for (let i = 0; i <= STEPS; i++) {
    const span = document.createElement('span');
    span.textContent = formatHMS((dur * i) / STEPS);
    ticks.appendChild(span);
  }
}

/* Считает раскладку клипов от точки старта — та же арифметика, что
   get_sequential_moments на сервере (см. src/youtube_analyzer.py), просто
   заранее, для превью на ленте. */
function seqComputeSegments() {
  const count = Math.max(1, Math.min(20, +$('top').value || 1));
  const len = Math.max(5, +$('maxDuration').value || 45);
  const dur = seqVideo.duration;
  const segs = [];
  let cur = seqStartSeconds;
  for (let i = 0; i < count; i++) {
    if (dur && cur >= dur) break;
    let end = cur + len;
    if (dur && end > dur) end = dur;
    segs.push({ start: cur, end, i: i + 1 });
    cur = end;
  }
  return segs;
}

function renderSeqSegments(segs) {
  const wrap = $('seqSegs');
  const dur = seqMaxDuration();
  wrap.innerHTML = '';
  segs.forEach(seg => {
    const el = document.createElement('div');
    el.className = 'seqtl__seg';
    el.style.left = ((seg.start / dur) * 100) + '%';
    // Минимум по ширине — на многочасовом видео пара клипов по 45с иначе
    // сжимается до долей пикселя и с ленты пропадает целиком. Не масштаб (за
    // реальные пропорции отвечает renderSeqDetail), а просто "здесь что-то
    // есть, не пусто".
    el.style.width = Math.max(0.6, (Math.max(0, (seg.end - seg.start)) / dur) * 100) + '%';
    const label = document.createElement('i');
    label.textContent = seg.i;
    el.appendChild(label);
    wrap.appendChild(el);
  });
}

/* Крупный план окна клипов — свой масштаб (не [0, вся длина видео], а
   [первый клип - отступ, последний клип + отступ]), поэтому даже 45-секундный
   клип на 2-часовом ролике получает реальную, читаемую ширину. Показывается
   только когда клипы и так занимают заметную долю общей шкалы — незачем
   дублировать то, что и на ней прекрасно видно. */
const SEQ_DETAIL_MAX_SHARE = 0.12;

function renderSeqDetail(segs) {
  const wrap = $('seqDetail');
  if (!segs.length || !seqVideo.duration) { wrap.hidden = true; return; }

  const winStart0 = segs[0].start, winEnd0 = segs[segs.length - 1].end;
  const share = (winEnd0 - winStart0) / seqMaxDuration();
  if (share >= SEQ_DETAIL_MAX_SHARE) { wrap.hidden = true; return; }
  wrap.hidden = false;

  const pad = Math.max((winEnd0 - winStart0) * 0.08, 3);
  const winStart = Math.max(0, winStart0 - pad);
  const winEnd = Math.min(seqVideo.duration, winEnd0 + pad);
  const winSpan = Math.max(1, winEnd - winStart);

  const segWrap = $('seqDetailSegs');
  segWrap.innerHTML = '';
  segs.forEach(seg => {
    const el = document.createElement('div');
    el.className = 'seqtl__seg';
    el.style.left = ((seg.start - winStart) / winSpan * 100) + '%';
    el.style.width = (Math.max(0, seg.end - seg.start) / winSpan * 100) + '%';
    const label = document.createElement('i');
    label.textContent = seg.i;
    el.appendChild(label);
    segWrap.appendChild(el);
  });

  const ticks = $('seqDetailTicks');
  ticks.innerHTML = '';
  const STEPS = 4;
  for (let i = 0; i <= STEPS; i++) {
    const span = document.createElement('span');
    span.textContent = formatHMS(winStart + (winSpan * i) / STEPS);
    ticks.appendChild(span);
  }
}

/* Компактно: "5 × 45с · 00:12:30–00:16:15" — то же самое, что уже видно на
   ленте сегментов, без повторения слов "клипов"/"с"/"до". */
function renderSeqSummary(segs) {
  const summary = $('seqSummary');
  if (!segs.length) { summary.textContent = ''; return; }
  const len = +$('maxDuration').value || 45;
  const last = segs[segs.length - 1];
  summary.textContent = `${segs.length} × ${humanSeconds(len)} · ${formatHMS(seqStartSeconds)}–${formatHMS(last.end)}`;
}

function renderSeqTimeline() {
  if (radioValue('mode') !== 'sequential' || radioValue('platform') !== 'youtube') return;

  const track = $('seqTrack');
  const marker = $('seqMarker');
  const hint = $('seqHint');
  const tr = seqTr();

  const hasVideo = !!seqVideo.duration;
  track.classList.toggle('is-empty', !hasVideo);
  hint.classList.remove('is-error');
  $('seqPlayerWrap').hidden = !hasVideo;

  if (!hasVideo) {
    hint.textContent = seqVideo._error ? tr['hint_seq_timeline_error']
      : (seqVideo._loading ? tr['hint_seq_timeline_loading'] : tr['hint_seq_timeline_empty']);
    hint.classList.toggle('is-error', !!seqVideo._error);
    $('seqSegs').innerHTML = '';
    $('seqHeat').innerHTML = '';
    $('seqCursorTime').textContent = '';
    $('seqDetail').hidden = true;
    marker.style.left = '0%';
    renderSeqSummary([]);
    return;
  }

  hint.textContent = seqVideo.heatmap && seqVideo.heatmap.length ? '' : tr['hint_seq_timeline_no_heatmap'];
  marker.setAttribute('aria-valuemax', String(seqVideo.duration));

  if (seqVideo._renderedId !== seqVideo.id) {
    renderSeqHeatmap();
    renderSeqTicks();
    seqSetThumbnail(seqVideo.id);
    seqEnsurePlayerApi();
    seqSyncPlayer();
    seqVideo._renderedId = seqVideo.id;
  }

  renderSeqCursor();

  const segs = seqComputeSegments();
  renderSeqSegments(segs);
  renderSeqDetail(segs);
  renderSeqSummary(segs);
}

function seqPointToSeconds(clientX) {
  const track = $('seqTrack');
  const rect = track.getBoundingClientRect();
  const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
  return ratio * seqMaxDuration();
}

(function initSeqTimelineInteraction() {
  const track = $('seqTrack');
  const marker = $('seqMarker');
  if (!track || !marker) return;

  function onMove(clientX) {
    if (seqScrubbing) {
      // Тащат саму линию — двигаем только курсор-превью, точку старта и
      // сегменты не трогаем вовсе.
      seqCursorSeconds = Math.max(0, Math.min(seqPointToSeconds(clientX), seqMaxDuration()));
      renderSeqCursor();
    } else {
      setSeqStart(seqPointToSeconds(clientX));
    }
  }

  track.addEventListener('pointerdown', e => {
    if (!seqVideo.duration) return;
    // Не отдаём жест браузеру: без этого он иногда сам решал, что тронутая
    // линия — это прокрутка/пан, и рвал драг через pointercancel на первых
    // же пикселях движения (см. touch-action:none у .seqtl__marker — то же
    // самое, второй слой подстраховки).
    e.preventDefault();
    // Драг начался именно на линии/её остриях — двигаем только её (скраб),
    // без переноса группы клипов. Клик по свободному месту ленты — как и
    // раньше, сразу переносит точку старта туда.
    seqScrubbing = e.target === marker || marker.contains(e.target);
    seqDragging = !seqScrubbing;
    seqStopCursorPolling(); // не спорить с живым курсором, пока человек тащит сам
    marker.classList.add('is-dragging');
    // preventDefault() выше в некоторых браузерах заодно гасит нативную
    // фокусировку по клику — а без фокуса на маркере не сработают стрелки
    // после отпускания. Ставим фокус сами, раз уж явно взаимодействуют
    // с этим контролом.
    marker.focus({ preventScroll: true });
    onMove(e.clientX);
    track.setPointerCapture && track.setPointerCapture(e.pointerId);
  });
  track.addEventListener('pointermove', e => { if (seqDragging || seqScrubbing) onMove(e.clientX); });
  // Плеер синкается по отпусканию, а не на каждый pointermove — иначе драг
  // засыпает embed десятками seekTo в секунду и превращается в дёрганое видео.
  window.addEventListener('pointerup', () => {
    if (seqDragging) seqSeekPlayer();
    else if (seqScrubbing) seqSeekPlayerTo(seqCursorSeconds);
    seqDragging = false;
    seqScrubbing = false;
    marker.classList.remove('is-dragging');
  });
  window.addEventListener('pointercancel', () => {
    seqDragging = false;
    seqScrubbing = false;
    marker.classList.remove('is-dragging');
  });

  marker.addEventListener('keydown', e => {
    if (!seqVideo.duration) return;
    const step = e.shiftKey ? 30 : 5;
    if (e.key === 'ArrowLeft') { setSeqStart(seqStartSeconds - step); seqSeekPlayer(); e.preventDefault(); }
    else if (e.key === 'ArrowRight') { setSeqStart(seqStartSeconds + step); seqSeekPlayer(); e.preventDefault(); }
  });

  $('seqStartText').addEventListener('change', () => {
    const val = parseHMS($('seqStartText').value);
    const field = $('seqStartText');
    if (val === null) {
      field.classList.add('is-invalid');
      field.value = formatHMS(seqStartSeconds);
      return;
    }
    field.classList.remove('is-invalid');
    setSeqStart(val, { fromText: true });
    $('seqStartText').value = formatHMS(seqStartSeconds);
    seqSeekPlayer();
  });
})();

/* ---------------- Встроенный плеер: смотрим и слушаем, откуда начинается
   старт, прямо на этой же странице, вместо прыжков на YouTube и обратно. ---------------- */
let seqPlayer = null;
let seqPlayerVideoId = null;
let seqPlayerApiReady = false;
let seqCursorInterval = null;

/* Пока видео играет, полоса-курсор идёт вместе с ним — опрашиваем плеер,
   потому что у IFrame API нет события "время обновилось", только смены
   состояния (playing/paused/...). */
function seqStartCursorPolling() {
  if (seqCursorInterval) return;
  seqCursorInterval = setInterval(() => {
    if (seqDragging || !seqPlayer || typeof seqPlayer.getCurrentTime !== 'function') return;
    seqCursorSeconds = seqPlayer.getCurrentTime();
    renderSeqCursor();
  }, 200);
}
function seqStopCursorPolling() {
  clearInterval(seqCursorInterval);
  seqCursorInterval = null;
}

function seqEnsurePlayerApi() {
  if (window.YT && window.YT.Player) { seqPlayerApiReady = true; seqSyncPlayer(); return; }
  if (document.getElementById('seqYtApiScript')) return;
  const prevReady = window.onYouTubeIframeAPIReady;
  window.onYouTubeIframeAPIReady = () => {
    seqPlayerApiReady = true;
    if (typeof prevReady === 'function') prevReady();
    seqSyncPlayer();
  };
  const tag = document.createElement('script');
  tag.id = 'seqYtApiScript';
  tag.src = 'https://www.youtube.com/iframe_api';
  document.head.appendChild(tag);
}

/* Статичная миниатюра ролика вместо чёрного экрана, пока грузится сам
   IFrame API (сеть + инициализация плеера) — i.ytimg.com отдаёт её без
   API-ключа и почти мгновенно, задолго до того, как встроенный плеер
   вообще готов что-то показать. */
function seqSetThumbnail(id) {
  const img = $('seqPlayerThumb');
  if (!img || !id) return;
  img.src = `https://i.ytimg.com/vi/${id}/hqdefault.jpg`;
  img.classList.add('is-visible'); // виден, пока плеер не готов — см. onReady в seqSyncPlayer
}

function seqSyncPlayer() {
  if (!seqPlayerApiReady || !seqVideo.id || !document.getElementById('seqPlayer')) return;
  if (seqPlayer && seqPlayerVideoId === seqVideo.id) return; // тот же ролик — пересоздавать незачем
  seqPlayerVideoId = seqVideo.id;
  if (seqPlayer && typeof seqPlayer.cueVideoById === 'function') {
    // cueVideoById, а не loadVideoById: у loadVideoById проигрывание
    // начинается само — так и утекало неожиданное автовоспроизведение при
    // смене ролика. cueVideoById грузит кадр на нужной секунде и стоит на
    // паузе, запуск — из самого интерфейса YouTube. Плеер уже готов (мы тут
    // только на уже существующем инстансе), так что превью можно убрать сразу.
    seqPlayer.cueVideoById(seqVideo.id, seqStartSeconds);
    $('seqPlayerThumb').classList.remove('is-visible');
    return;
  }
  seqPlayer = new YT.Player('seqPlayer', {
    videoId: seqVideo.id,
    playerVars: { rel: 0, modestbranding: 1, playsinline: 1, autoplay: 0,
                  start: Math.floor(seqStartSeconds) },
    events: {
      // Без ручного seekTo здесь: playerVars.start уже кладёт плеер на нужную
      // секунду, на паузе (autoplay:0), без единого лишнего вызова — именно
      // seekTo раньше форсировал переход через BUFFERING и мигал чёрным.
      //
      // Зато onReady обязателен: по умолчанию был виден только наш
      // статичный превью-кадр, а не родной интерфейс YouTube (тайтл, кнопка
      // play, шкала) — свежесозданный плеер не всегда шлёт onStateChange
      // сам по себе (первое, что от него приходит, часто UNSTARTED, а не
      // «стабильное» состояние), так что ждать состояния, чтобы убрать
      // превью, можно было бесконечно. onReady срабатывает гарантированно и
      // означает именно то, что нужно: плеер готов показывать свой интерфейс.
      onReady: () => { $('seqPlayerThumb').classList.remove('is-visible'); },
      onStateChange: e => {
        const playing = e.data === YT.PlayerState.PLAYING;
        if (playing) seqStartCursorPolling(); else seqStopCursorPolling();
      },
    },
  });
}

function seqSeekPlayerTo(seconds) {
  if (seqPlayer && typeof seqPlayer.seekTo === 'function') {
    try { seqPlayer.seekTo(seconds, true); } catch (e) {}
  }
}

function seqSeekPlayer() {
  seqSeekPlayerTo(seqStartSeconds);
}

function seqPausePlayer() {
  seqStopCursorPolling();
  if (seqPlayer && typeof seqPlayer.pauseVideo === 'function') {
    try { seqPlayer.pauseVideo(); } catch (e) {}
  }
}

(function initSeqUseHereButton() {
  const btn = $('seqUseHereBtn');
  if (!btn) return;
  btn.addEventListener('click', () => {
    if (!seqPlayer || typeof seqPlayer.getCurrentTime !== 'function') return;
    setSeqStart(seqPlayer.getCurrentTime());
  });
})();

$('dynamicDuration').addEventListener('change', () => {
  $('dynTgl').classList.toggle('is-on', $('dynamicDuration').checked);
});

/* Подпись автора — привычка человека, а не свойство одной записи: кто
   подписывает клипы, делает это всегда. Поэтому выбор помнится между
   запусками, в отличие от параметров самого прогона. */
const SOURCE_CREDIT_KEY = 'peakclip_source_credit';
try { $('sourceCredit').checked = localStorage.getItem(SOURCE_CREDIT_KEY) === '1'; } catch { /* приватный режим */ }
$('sourceCredit').addEventListener('change', () => {
  try { localStorage.setItem(SOURCE_CREDIT_KEY, $('sourceCredit').checked ? '1' : '0'); } catch { /* приватный режим */ }
});

function debounce(fn, ms) {
  let h = null;
  return (...args) => { clearTimeout(h); h = setTimeout(() => fn(...args), ms); };
}

function looksLikeYoutubeUrl(url) {
  return /(youtube\.com|youtu\.be)/i.test(url || '');
}

async function fetchYoutubeInfo(url) {
  const token = ++seqFetchToken;
  seqVideo = { url, id: null, duration: null, heatmap: null, _loading: true, _error: false };
  renderSeqTimeline();
  try {
    const res = await fetch('/api/youtube/info?url=' + encodeURIComponent(url));
    const data = await res.json();
    if (token !== seqFetchToken) return; // a newer request superseded this one
    if (!res.ok || !data.duration) {
      seqVideo = { url, id: null, duration: null, heatmap: null, _loading: false, _error: true };
    } else {
      seqVideo = { url, id: data.id, duration: data.duration, heatmap: data.heatmap || null,
                   _loading: false, _error: false };
      setSeqStart(seqStartSeconds); // reclamp to the now-known duration
    }
  } catch (e) {
    if (token !== seqFetchToken) return;
    seqVideo = { url, id: null, duration: null, heatmap: null, _loading: false, _error: true };
  }
  renderSeqTimeline();
}

const debouncedFetchYoutubeInfo = debounce(fetchYoutubeInfo, 600);

function maybeFetchYoutubeInfo() {
  if (radioValue('platform') !== 'youtube') return;
  const url = $('url').value.trim();
  if (!looksLikeYoutubeUrl(url) || url === seqVideo.url) return;
  debouncedFetchYoutubeInfo(url);
}

$('url').addEventListener('input', maybeFetchYoutubeInfo);
$('url').addEventListener('change', maybeFetchYoutubeInfo);

/* Ссылка появилась в поле — вставкой, подсказкой браузера или вводом с
   пустого — рамка вспыхивает, по полю проходит полоса света. Это
   подтверждение «принято», а не украшение: вставка из буфера меняет поле
   без единого нажатия, и без отклика её легко не заметить. Замена одной
   ссылки другой вводом с клавиатуры не мигает — только вставка. */
function flashUrlField() {
  const field = $('urlField');
  field.classList.remove('is-flash');
  void field.offsetWidth;   // перезапуск анимации, если вставляют подряд
  field.classList.add('is-flash');
}
let urlWasEmpty = !$('url').value.trim();
$('url').addEventListener('paste', () => requestAnimationFrame(flashUrlField));
$('url').addEventListener('input', e => {
  const empty = !$('url').value.trim();
  if (urlWasEmpty && !empty && e.inputType !== 'insertFromPaste') flashUrlField();
  urlWasEmpty = empty;
  // Ссылку вставили — «введите ссылку» под кнопкой больше не правда. Прочие
  // отказы (квота, пул) от ссылки не зависят и остаются до следующего нажатия.
  const err = $('startError');
  if (!empty && err && err.textContent === tk('err_no_url')) clearStartError();
});
$('urlField').addEventListener('animationend', e => {
  if (e.animationName === 'urlbox-sweep') $('urlField').classList.remove('is-flash');
});

// Surface a broken environment immediately instead of letting the user
// paste a link and watch nothing happen.
(async function checkHealth() {
  try {
    const data = await (await fetch('/api/health')).json();
    if (!data.ok) {
      // Список недостающих программ и команду пересборки сервер теперь
      // показывает только владельцу машины и администратору (8.4 плана):
      // постороннему человеку это не помощь, а рассказ об устройстве
      // сервера. Ему — что сломалось у нас, а не у него.
      const broken = Array.isArray(data.missing_tools)
        ? 'Не хватает инструментов: ' + data.missing_tools.join(', ') +
          '. Пересоберите образ: docker compose up --build'
        : 'Сервис сейчас не может нарезать клипы. Мы уже знаем об этом — ' +
          'попробуйте позже.';
      showBanner(broken);
      // Кнопка выключена — и причина должна стоять рядом с ней, а не только
      // вверху страницы: иначе внизу формы видна просто мёртвая кнопка.
      showStartError(broken);
      $('startBtn').disabled = true;
    }
    // Без faster-whisper пайплайн доходит до конца, но молча отдаёт клипы без
    // текста: раньше об этом знал только журнал, теперь — сама форма.
    if (data.asr === false) {
      ASR_OK = false;
      lockSubtitles();
    }
    const ollama = data.reranker || {};
    const ollamaOk = !!(ollama.reachable && ollama.model_available);
    $('ollamaStatus').textContent = ollamaOk ? 'Ollama готов'
      : ollama.reachable ? 'Ollama: нет модели' : 'Ollama не запущен';
    $('ollamaStatus').classList.toggle('mopt__tag--warn', !ollamaOk);
    const localMl = data.local_ml || {};
    LOCAL_ML_OK = localMl.available === true;
    $('methodMlReason').textContent = localMl.reason || '';
    syncMethod();
    try {
      const lore = await (await fetch('/api/lore/status')).json();
      $('loreStatus').textContent = `Лор: ${lore.post_count || 0} постов, ${lore.fact_count || 0} фактов`;
    } catch (e) { /* lore is optional */ }
    if (data.faces === false) noteFacesUnavailable(data.faces_status || {});
    // Без лиц модели всё равно не за кем следить — там уже висит совет про
    // лица, и второй поверх него только путал бы.
    else if (data.asd === false) noteAsdUnavailable(data.asd_problems || {});
  } catch (e) { /* server not reachable yet */ }
})();

/* Модель распознавания говорящего недоступна — чаще всего это не собранный
   заново образ или недостающий пакет. Сервер сообщал об этом и раньше, но
   форма поле не читала, и несколько прогонов модель молча не работала: в
   контейнере не импортировался пакет MFCC. Показываем саму причину — по
   «чего-то не хватает» её не найти. */
function noteAsdUnavailable(problems) {
  const tr = currentTr();
  const el = $('facesWarn');
  if (!el) return;
  const cause = Object.entries(problems).map(([part, why]) => `${part}: ${why}`).join('; ');
  // Причина и команда пересборки — только когда сервер их дал, то есть
  // владельцу машины или администратору. Постороннему человеку достаточно
  // знать, что кадрирование сейчас проще обычного: чинить установку сервиса
  // он всё равно не будет (8.4 плана).
  el.innerHTML = esc(tr['js_asd_unavailable'] || 'Слежение за говорящим выключено.')
    + (cause ? ' <code>' + esc(cause) + '</code> <code>docker compose up -d --build</code>' : '');
  el.classList.remove('hidden');
}

/* Карточку не блокируем: без лиц режим по-прежнему даёт корректный клип,
   просто кадрирование в нём проще. Блокировать работающий вариант было бы
   хуже, чем объяснить, чем он сейчас является. */
function noteFacesUnavailable(status) {
  const tr = currentTr();
  const el = $('facesWarn');
  if (!el) return;
  // Половины ставятся по-разному, поэтому и совет разный. Универсальное
  // «пересоберите образ» человеку с собранным образом и без модели не помогает.
  const fix = status.opencv === true && status.model === false
    ? { text: tr['js_faces_no_model'], code: 'bin/models/face_detection_yunet_2023mar.onnx' }
    : { text: tr['js_faces_no_cv'], code: 'docker compose up -d --build' };
  // Пусто — значит сервер не стал рассказывать постороннему, чего именно ему
  // не хватает; совет по установке тогда тоже ни к чему (8.4 плана).
  const known = status.opencv !== undefined || status.model !== undefined;
  el.innerHTML = esc(fix.text || 'Слежение за лицом выключено. «Умный 9:16» сейчас '
    + 'даёт размытые поля.') + (known ? ' <code>' + esc(fix.code) + '</code>' : '');
  el.classList.remove('hidden');
}

/* Гость в сервисе с аккаунтами. Нарезка идёт только под аккаунтом, и раньше
   гость узнавал об этом отказом сервера — строкой с кодом под формой. Теперь
   его встречает окно «чтобы нарезать, войдите» (SignInPrompt в Layout.jsx).
   У локального инструмента аккаунтов нет, и там это окно не появляется.

   Спрашиваем /api/auth/me, а не /api/health: здоровье опрашивает Ollama и
   модели и отвечает 3–4 секунды — столько после нажатия ничего бы не
   происходило. 401 значит «сервис с аккаунтами, а вы гость»; у локального
   инструмента маршрута нет вовсе (404), и окно там не нужно. */
async function needsAccount() {
  if (await loadAccount()) return false;
  try {
    return (await fetch('/api/auth/me')).status === 401;
  } catch {
    return false;   // сервер не ответил — пусть о нём скажет сам запуск
  }
}

function askToSignIn() {
  window.dispatchEvent(new CustomEvent('peakclip:need-account'));
}

async function startJob() {
  // Раньше всех проверок формы: гостю исправлять в ней нечего, а строка «нет
  // ссылки» перед окном входа только сбила бы с толку.
  if (await needsAccount()) {
    askToSignIn();
    return;
  }

  const url = $('url').value.trim();
  if (!url) {
    showStartError(tk('err_no_url'));
    // Фокус без прокрутки: прыжок к полю наверху утащил бы с экрана и
    // кнопку, и объяснение рядом с ней. Поле при этом уже ждёт ввода.
    $('url').focus({ preventScroll: true });
    return;
  }
  clearStartError();
  clearBanner();

  // Запись, которая заведомо не влезет в тариф, воркер всё равно отобьёт —
  // только после очереди и ожидания. Причина уже написана под кнопкой;
  // повторяем её там, куда человек смотрит после нажатия.
  const blocked = quotaBlock();
  if (blocked) {
    showStartError(blocked);
    return;
  }

  // Вне YouTube карточка метода видна, а пул вне режима разработчика считается
  // сам и всегда в границах. Выйти за них можно только ручным вводом в режиме
  // разработчика — туда и возвращаем фокус.
  const reranker = rerankerValue();
  if (radioValue('platform') === 'twitch') {
    const [min, max] = poolBounds(reranker, +$('top').value || 1);
    const count = +$('candidateCount').value;
    if (count < min || count > max) {
      showStartError(tk('err_pool_range', 'Пул кандидатов для этого метода — от {min} до {max}.')
        .replace('{min}', min).replace('{max}', max));
      $('candidateCount').focus({ preventScroll: true });
      return;
    }
  }

  const body = {
    url,
    top: +$('top').value,
    candidate_count: +$('candidateCount').value,
    reranker,
    comparison_mode: false,
    max_duration: +$('maxDuration').value,
    ignore_start: +$('ignoreStart').value,
    ignore_end: +$('ignoreEnd').value,
    delay_compensation: +$('delay').value,
    burn_subs: $('burnSubs').checked,
    use_asr: true,
    refine: radioValue('cutQuality') === 'deep',
    // Группы «Как будет выглядеть» ничем не подсвечены заранее (см.
    // initFormLogic/resOpts-qualityGroup чуть выше) — можно нажать
    // «Запустить», не дойдя до какой-то из них. Тогда шлём тот же дефолт,
    // что раньше стоял прямо в разметке, просто он больше не показан
    // как якобы уже выбранный.
    vertical: radioValue('vertical') || 'off',
    subtitle_style: radioValue('subtitleStyle') || 'tiktok_classic',
    resolution: radioValue('resolution') || '1080p',
    // Модель распознавания одна — large-v3-turbo; старую (small) сняли из формы.
    asr_model: 'large-v3-turbo',
    platform: radioValue('platform'),
    mode: radioValue('mode'),
    seq_start: +$('seqStart').value,
    dynamic_duration: $('dynamicDuration').checked,
    source_credit: $('sourceCredit').checked,
  };
  LAST_BURN = body.burn_subs;
  LAST_VERTICAL = body.vertical;

  $('startBtn').disabled = true;
  show('status-section');
  resetReveal();
  hide('clips-section');
  hide('plot-section');
  $('momentsTrack').innerHTML = '';
  $('momentsAxis').innerHTML = '';
  $('momentsReadout').textContent = '';
  _lastMoments = null;
  _pinnedMoment = null;
  _signal = null;
  _momentsKey = '';
  // Новый прогон — новые клипы: окно предыдущего закрывается до того, как из
  // него вынут карточку, иначе оно осталось бы висеть пустым.
  closeStage();
  STAGE_KEYS = [];
  $('clipsList').innerHTML = '';
  $('clipDeck').innerHTML = '';
  $('clipsVerdict').innerHTML = '';
  // Ключи карточек теперь держатся за candidate_id прошлого прогона: без
  // очистки карта росла бы от запуска к запуску.
  titleStyles.clear();
  colorGrades.clear();
  RENDERED_CLIPS = 0;
  $('log').textContent = '';
  $('stageText').textContent = tk('status_running');
  $('stageTime').textContent = '0:00';
  clearStatusFailure();
  $('status-section').scrollIntoView({ behavior: REDUCED ? 'auto' : 'smooth', block: 'start' });

  const res = await submitJob('/api/jobs', body, {
    // devHeaders — режим разработчика: сервер снимет лимиты, если разрешено.
    headers: devHeaders(),
  });
  const data = await res.json();

  if (!res.ok) {
    $('startBtn').disabled = false;
    hide('status-section');
    // 401 — сессия кончилась, пока страница была открыта: разговор тот же,
    // что с гостем.
    if (res.status === 401) {
      askToSignIn();
      return;
    }
    // 402 — отказ тарифа: сервер прислал код и числа, слова собирает
    // интерфейс. Коды аккаунта (адрес не подтверждён) переводит та же таблица,
    // что и окно входа. Остальные ответы — готовая строка, как и раньше.
    const detail = data.detail;
    showStartError(res.status === 402 ? quotaRefusal(detail)
                   : (errorText(tk, detail) || detail || tk('err_start')),
                   // Адрес не подтверждён — рядом с отказом сразу кнопка
                   // нового письма, а не отсылка искать её где-то ещё.
                   { resend: detail === 'email_not_verified' });
    return;
  }

  CURRENT_JOB = data.job_id;
  CURRENT_RUN_ID = null;
  const cBtn = $('cancelBtn');
  if (cBtn) {
    cBtn.style.display = 'inline-block';
    cBtn.disabled = false;
    cBtn.textContent = tk('btn_cancel', 'Остановить');
  }

  startJobClock();
  LOG_LINES = [];
  LOG_AT = 0;
  poller = setInterval(() => pollJob(data.job_id), 1200);
}

function renderStats(p) {
  const cells = [];
  if (p.vod && p.vod.duration) {
    const min = Math.round(p.vod.duration / 60);
    cells.push([tk('js_stream_dur'), min + ' ' + tk('js_min')]);
  }
  if (p.scan) {
    cells.push([p.scan.phase === 'refine' ? tk('js_refined') : tk('js_scanned'),
                p.scan.done + ' / ' + p.scan.total]);
    cells.push([tk('js_msgs'), p.scan.messages.toLocaleString(localStorage.getItem('ui_lang') || 'ru')]);
  }
  if (p.coverage !== null && p.coverage !== undefined) {
    cells.push([tk('js_coverage'), p.coverage + '%']);
  }
  // Per-clip detail is only meaningful while cutting is actually happening.
  if (p.cutting && p.stage !== 'done') {
    cells.push([tk('js_clip'), p.cutting.current + ' / ' + p.cutting.total]);
    if (p.cutting.step) cells.push([tk('js_step'), p.cutting.step]);
  }
  $('stats').innerHTML = cells.map(([k, v]) =>
    `<div class="stat"><div class="k">${k}</div><div class="v">${v}</div></div>`).join('');
}

function renderSteps(stage) {
  // На ошибке сервер выставляет стадию "error", которой нет в списке шагов —
  // без этого все чипы разом гасли и терялось единственное место, где видно,
  // на чём именно всё встало. Держим последний настоящий этап и подсвечиваем
  // его: под .is-failed он красный.
  if (stage === 'error') stage = lastLiveStage;
  else if (stage) lastLiveStage = stage;

  const currentIdx = STAGE_ORDER.indexOf(stage === 'moments' ? 'refining' : stage);
  document.querySelectorAll('#steps li').forEach(li => {
    const idx = STAGE_ORDER.indexOf(li.dataset.stage);
    li.classList.remove('active', 'done');
    if (stage === 'done') { li.classList.add('done'); return; }
    if (idx < currentIdx) li.classList.add('done');
    else if (idx === currentIdx) li.classList.add('active');
  });
}

let _lastMoments = null;
let _vodDuration = 0;
let _signal = null;
let _momentsKey = '';

/* Кривая активности приходит одним объектом {duration, values} и меняется раз
   за прогон, поэтому сравнение по длине и первому значению здесь достаточно,
   а перерисовка на каждый опрос прогресса — нет. */
function setSignal(signal) {
  const same = (!signal && !_signal) || (signal && _signal
    && signal.values.length === _signal.values.length
    && signal.duration === _signal.duration
    && signal.values[0] === _signal.values[0]);
  if (same) return;
  _signal = signal && signal.values && signal.values.length >= 2 ? signal : null;
  if (_lastMoments) renderMoments(_lastMoments);
}
let _pinnedMoment = null;

function setVodDuration(seconds) {
  const value = Number(seconds) || 0;
  if (value === _vodDuration) return;
  _vodDuration = value;
  if (_lastMoments) renderMoments(_lastMoments);
}

/* Таймкод в секунды. Момент и карточка клипа приходят из разных мест и
   записывают время по-разному — «1:50:00» и число секунд встречаются оба, — а
   связать их нужно. Общая единица снимает вопрос о формате. */
function toSeconds(value) {
  if (typeof value === 'number' && isFinite(value)) return value;
  const parts = String(value == null ? '' : value).split(':').map(Number);
  if (!parts.length || parts.some(n => !isFinite(n))) return 0;
  return parts.reduce((acc, n) => acc * 60 + n, 0);
}

/* Секунды события. Анализатор отдаёт их числом в `at`; у старых прогонов и у
   части источников есть только строка времени, поэтому она разбирается. */
function momentSeconds(m) {
  if (typeof m.at === 'number' && isFinite(m.at)) return m.at;
  return toSeconds(m.time);
}

/* Сила момента ОТНОСИТЕЛЬНО остальных в этом же прогоне.

   Абсолютная шкала здесь бесполезна, и это свойство самих данных, а не
   оформления: z считается по центрированному окну (analyzer.py), всплеск
   попадает внутрь собственного окна и поднимает свой же rolling_std, поэтому
   сильные пики упираются в потолок и различаются во втором знаке. Ярлыки с
   порогами 2.0/2.6/2.9 поверх такого распределения давали всем «Яркий момент».

   Нормировка на размах прогона возвращает различимость: маркер во всю высоту
   рядом с маркером в 60% читается мгновенно, «×2.9» рядом с «×2.6» — нет. */
function momentLevels(list) {
  const values = list.map(m => {
    const z = typeof m.z === 'number' ? m.z : parseFloat(m.z) || 0;
    return m.mode === 'sequential' ? 0 : z;
  });
  const max = Math.max.apply(null, values);
  const min = Math.min.apply(null, values);
  const span = max - min;
  // Без разброса (хронологический режим, один момент) все маркеры равны —
  // честнее, чем рисовать разницу, которой в данных нет.
  if (!(span > 0.01)) return values.map(() => 1);
  // Пол в 0.28: самый слабый момент всё равно попал в отбор, и маркер в ноль
  // высотой сказал бы о нём неправду.
  return values.map(v => 0.28 + 0.72 * ((v - min) / span));
}

function momentReadout(m, tr) {
  const bits = [`#${m.index}`, m.time];
  if (m.span) bits.push(`${m.span} ${t(tr, 'js_sec', 'с')}`);
  if (m.mode === 'sequential') {
    bits.push(t(tr, 'hype_sequential', 'По порядку'));
  } else {
    // Процентиль и число отреагировавших различают моменты куда лучше, чем z:
    // они не упираются в потолок и меряют разные вещи (место в записи и
    // сколько живых людей откликнулось).
    if (typeof m.percentile === 'number') {
      bits.push(`${t(tr, 'js_stronger_than', 'сильнее')} ${Math.round(m.percentile * 100)}% ${t(tr, 'js_of_record', 'записи')}`);
    }
    if (typeof m.reactors === 'number' && m.reactors > 0) {
      bits.push(`${Math.round(m.reactors)} ${t(tr, 'js_reactors', 'в реакции')}`);
    }
  }
  // Без экранирования: строка уходит и в textContent (там экранирование
  // показало бы «&amp;»), и в aria-label — но там экранируется целиком.
  if (m.chapter_title) bits.push(m.chapter_title);
  return bits.join(' · ');
}

/* Геометрия графика в единицах viewBox (0..1000 по x, 0..100 по y).

   Верхние 12 единиц — воздух под точку сильнейшего пика: она сидит НА кривой,
   и без запаса её кружок срезался бы краем. Нижние 4 — под линию основания. */
const CHART_TOP = 12;
const CHART_BASE = 96;

function chartY(value) {
  const v = Math.max(0, Math.min(1, Number(value) || 0));
  return CHART_BASE - v * (CHART_BASE - CHART_TOP);
}

/* Кривая строится ломаной по реально измеренным точкам, без сглаживания.
   Сглаживание дорисовало бы промежуточные значения, которых не измеряли, и
   сместило бы вершину относительно отметки пика над ней. */
function chartPaths(values) {
  if (!values || values.length < 2) return null;
  const step = 1000 / (values.length - 1);
  const points = values.map((v, i) => `${(i * step).toFixed(2)},${chartY(v).toFixed(2)}`);
  const line = 'M' + points.join(' L');
  const area = `${line} L1000,100 L0,100 Z`;
  return { line, area };
}

/* Шкала: основание и половина. Не украшение — без них «высоко» читается только
   в сравнении с соседями. Но и четырёх линий не нужно: на семидесяти пикселях
   они складываются в штриховку и спорят с кривой. */
function chartGrid() {
  const half = chartY(0.5).toFixed(2);
  return `<line class="peakchart__grid" x1="0" y1="${half}" x2="1000" y2="${half}"
      vector-effect="non-scaling-stroke"/>
    <line class="peakchart__base" x1="0" y1="${CHART_BASE}" x2="1000" y2="${CHART_BASE}"
      vector-effect="non-scaling-stroke"/>`;
}

/* Подсветка найденных пиков.

   Здесь была ловушка. Окно реакции (clip_start..clip_end) — настоящее
   измерение, и первым делом хотелось нарисовать его как отрезок в масштабе.
   Но сорок секунд на четырёхчасовой записи это 0.29% ширины: полоса уходила в
   пол видимости, и у всех пиков она выходила одинаковой. Ширина при этом
   ВЫГЛЯДЕЛА бы как длительность, не будучи ею — то есть врала бы.

   Поэтому подсветка честно оформлена мягким столбом свечения, а не отрезком с
   гранями: она отмечает место, а не размечает интервал. Точную длительность
   говорит строка подробностей. Когда окно реакции достаточно широкое (короткая
   запись, длинный клип), столб растягивается до настоящих границ. */
const BAND_MIN = 14;   // единицы viewBox: ~14px при ширине графика 1000

function momentBands(list, total) {
  if (!(total > 0)) return '';
  return list.map((m, i) => {
    const at = momentSeconds(m);
    const from = typeof m.from === 'number' ? m.from : at;
    const to = typeof m.to === 'number' && m.to > from ? m.to : at;
    const real = ((to - from) / total) * 1000;
    const w = Math.max(BAND_MIN, real);
    const centre = ((from + to) / 2 / total) * 1000;
    const x = Math.max(0, Math.min(1000 - w, centre - w / 2));
    return `<rect class="peakchart__band${m.index === 1 ? ' peakchart__band--top' : ''}"
        data-band="${i}" x="${x.toFixed(2)}" y="0" width="${w.toFixed(2)}" height="${CHART_BASE}"/>`;
  }).join('');
}

/* Значение сигнала в момент времени — по нему точка пика садится на кривую. */
function signalAt(seconds, total) {
  const values = _signal && _signal.values;
  if (!values || !values.length || !(total > 0)) return null;
  const i = Math.round((seconds / total) * (values.length - 1));
  return values[Math.max(0, Math.min(values.length - 1, i))];
}

function renderMoments(moments) {
  if (moments && moments.length) _lastMoments = moments;
  else if (!_lastMoments) return;
  const list = moments || _lastMoments;

  const tr = currentTr();
  show('tabPeaks');

  const track = $('momentsTrack');
  const axis = $('momentsAxis');
  const plot = $('momentsPlot');
  if (!track || !axis) return;

  // renderMoments зовётся на каждый опрос прогресса, а меняются моменты редко.
  // Без этой проверки разметка пересобиралась бы раз в секунду: кривая заново
  // проигрывала бы появление, а фокус слетал бы с отметки прямо под пальцами у
  // того, кто идёт по графику клавишей Tab.
  const key = [
    list.length,
    list.map(m => `${m.index}:${momentSeconds(m)}:${m.z}`).join(','),
    _vodDuration,
    _signal ? `${_signal.duration}:${_signal.values.length}:${_signal.values[0]}` : '',
    localStorage.getItem('ui_lang') || 'ru',
  ].join('|');
  if (key === _momentsKey) return;
  _momentsKey = key;

  // Длину записи предпочитаем ту, что пришла вместе с сигналом: кривая
  // нарисована ровно на ней, и отметки обязаны лежать в той же шкале.
  const lastAt = list.reduce((max, m) => Math.max(max, momentSeconds(m)), 0);
  const total = (_signal && _signal.duration) || (_vodDuration > lastAt ? _vodDuration : 0)
                || lastAt * 1.04 || 1;

  const paths = chartPaths(_signal && _signal.values);
  if (plot) {
    // Порядок слоёв снизу вверх: сетка, подсветка окон реакции, заливка,
    // линия. Полосы лежат ПОД кривой — они размечают запись, а не перекрывают
    // измерение.
    plot.innerHTML = paths
      ? chartGrid() + momentBands(list, total) + `
      <path class="peakchart__area" d="${paths.area}"/>
      <path class="peakchart__line" d="${paths.line}" vector-effect="non-scaling-stroke"/>`
      : '';
  }
  const root = $('momentsRail');
  if (root) root.classList.toggle('has-curve', !!paths);

  // Без кривой (старый прогон, хронологический режим) точка садится на высоту
  // по относительной силе — график читается как леденцовый, а не ломается.
  const levels = momentLevels(list);

  track.innerHTML = list.map((m, i) => {
    const at = momentSeconds(m);
    const pos = Math.min(100, Math.max(0, (at / total) * 100));
    const value = paths ? signalAt(at, total) : levels[i];
    const label = `${t(tr, 'js_rank', 'Место')} ${m.index}, ${m.time}. ${momentReadout(m, tr)}`;
    return `<button type="button" class="peakmark${m.index === 1 ? ' peakmark--top' : ''}"
        style="--at:${pos.toFixed(3)}%; --y:${chartY(value).toFixed(2)}%"
        data-moment="${i}" data-sec="${Math.round(at)}"
        aria-label="${esc(label)}"><i class="peakmark__stem" aria-hidden="true"></i><i
        class="peakmark__dot" aria-hidden="true"></i></button>`;
  }).join('');

  // Ось: начало, середина, конец. Трёх подписей хватает, чтобы прочитать
  // положение пика; больше — шум на пятнадцати пикселях высоты.
  axis.innerHTML = [0, total / 2, total]
    .map((s, i) => `<span class="peakchart__tick peakchart__tick--${['a', 'b', 'c'][i]}">${clock(s)}</span>`)
    .join('');

  const count = $('momentsCount');
  if (count) count.textContent = String(list.length);

  showMomentReadout(_pinnedMoment != null && list[_pinnedMoment] ? _pinnedMoment : 0, tr);
  if (_pinnedMoment != null && list[_pinnedMoment]) markPinned(_pinnedMoment);
}

/* Полосы живут в SVG, а ведёт их кнопка из другого слоя — селектором их не
   связать, поэтому класс переставляется руками. */
function markActiveBand(idx) {
  const plot = $('momentsPlot');
  if (!plot) return;
  plot.querySelectorAll('.peakchart__band').forEach(rect => {
    rect.classList.toggle('is-active', Number(rect.dataset.band) === idx);
  });
}

function showMomentReadout(idx, tr) {
  const out = $('momentsReadout');
  const list = _lastMoments;
  if (!out || !list || !list[idx]) return;
  out.textContent = momentReadout(list[idx], tr || currentTr());
  markActiveBand(idx);
}

function markPinned(idx) {
  const track = $('momentsTrack');
  if (!track) return;
  track.querySelectorAll('.peakmark').forEach(btn => {
    btn.classList.toggle('is-pinned', Number(btn.dataset.moment) === idx);
  });
}

/* Наведение и фокус читают строку подробностей, клик её закрепляет и уводит к
   карточке этого же клипа. Раньше «Найденные пики» и «Готовые клипы» были
   двумя несвязанными списками про одни и те же моменты. */
function handleMomentPointer(e) {
  const btn = e.target.closest && e.target.closest('.peakmark');
  if (!btn) return;
  showMomentReadout(Number(btn.dataset.moment));
}

/* Полка под корешками одна, и открыт бывает только один пане́ль — либо ни
   одного. Повторный клик по открытому корешку закрывает его: состояние «всё
   свёрнуто» здесь законное, обе полки нужны не каждому. */
/* Новый прогон — обе полки закрыты, корешок графика спрятан до появления
   пиков. Журнал остаётся: он полезен и пока нечего показывать. */
function resetReveal() {
  hide('tabPeaks');
  document.querySelectorAll('.reveal__tab').forEach(tab => {
    tab.setAttribute('aria-expanded', 'false');
    const pane = document.getElementById(tab.getAttribute('aria-controls'));
    if (pane) pane.classList.add('hidden');
  });
  const count = $('momentsCount');
  if (count) count.textContent = '';
}

function handleRevealTab(e) {
  const tab = e.target.closest && e.target.closest('.reveal__tab');
  if (!tab) return;
  const wrap = tab.closest('.reveal');
  if (!wrap) return;
  const open = tab.getAttribute('aria-expanded') === 'true';

  wrap.querySelectorAll('.reveal__tab').forEach(other => {
    const active = other === tab && !open;
    other.setAttribute('aria-expanded', String(active));
    const pane = document.getElementById(other.getAttribute('aria-controls'));
    if (pane) pane.classList.toggle('hidden', !active);
  });

  // Строка подробностей живёт в полке: пока она была закрыта, обновлять её
  // было некуда, поэтому при раскрытии возвращаем в неё текущий выбор.
  if (!open && tab.id === 'tabPeaks' && _lastMoments) {
    showMomentReadout(_pinnedMoment != null ? _pinnedMoment : 0);
  }
}

/* Перекрестие по кривой: где бы ни стоял указатель, видно время и уровень
   активности в этой секунде, а не только в отобранных пиках. Именно это и
   отличает график от набора отметок — у него читается вся запись. */
function handleChartMove(e) {
  const rail = $('momentsRail');
  if (!rail || !rail.classList.contains('has-curve')) return;
  if (!e.target.closest || !e.target.closest('#momentsRail')) return;
  // Над отметкой пика показываем сам пик: он точнее произвольной секунды.
  if (e.target.closest('.peakmark')) return;

  const plot = $('momentsPlot');
  const box = plot && plot.getBoundingClientRect();
  if (!box || !box.width) return;
  const ratio = Math.max(0, Math.min(1, (e.clientX - box.left) / box.width));

  const total = (_signal && _signal.duration) || _vodDuration || 0;
  const values = _signal.values;
  const value = values[Math.round(ratio * (values.length - 1))];

  const cursor = $('momentsCursor');
  if (cursor) {
    cursor.hidden = false;
    cursor.style.setProperty('--at', `${(ratio * 100).toFixed(3)}%`);
    cursor.style.setProperty('--y', `${chartY(value).toFixed(2)}%`);
  }

  // Указатель гуляет по записи, а не по конкретному пику: подсвеченной
  // остаётся закреплённая полоса, иначе подсветка мигала бы на каждом движении.
  markActiveBand(_pinnedMoment != null ? _pinnedMoment : 0);

  const out = $('momentsReadout');
  if (!out) return;
  const tr = currentTr();
  const at = total ? clock(ratio * total) : '';
  out.textContent = `${at} · ${t(tr, 'js_activity', 'активность')} ${Math.round(value * 100)}%`;
}

function hideChartCursor() {
  const cursor = $('momentsCursor');
  if (cursor) cursor.hidden = true;
}

/* Сброс строки — только когда указатель или фокус ушли с полосы целиком.
   Переход с маркера на соседний сбрасывать нечего: на нём тут же сработает
   наведение, и строка дважды за кадр меняла бы содержимое. */
function handleMomentLeave(e) {
  const rail = $('momentsRail');
  if (!rail) return;
  if (e.type === 'pointerleave' && e.target !== rail) return;
  if (e.type === 'focusout' && e.relatedTarget && rail.contains(e.relatedTarget)) return;
  if (e.type === 'focusout' && !rail.contains(e.target)) return;
  hideChartCursor();
  showMomentReadout(_pinnedMoment != null ? _pinnedMoment : 0);
}

function handleMomentClick(e) {
  const btn = e.target.closest('.peakmark');
  if (!btn) return;
  const idx = Number(btn.dataset.moment);
  _pinnedMoment = idx;
  markPinned(idx);
  showMomentReadout(idx);

  // Связь по времени события: единственное, что у момента и карточки клипа
  // заведомо общее. Сравниваются секунды, а не строки: границы клипа по пути
  // округляются, и требовать совпадения до символа значило бы не найти
  // карточку почти никогда. Не нашлось в пределах трёх секунд — маркер просто
  // остаётся закреплённым, без прыжка и без сообщения об ошибке: клип этого
  // пика мог и не попасть в отбор.
  //
  // Раньше отметка прокручивала страницу к карточке и подсвечивала её. Теперь
  // она открывает клип на сцене: «почему выбран этот момент» и «вот что из него
  // вышло» — один вопрос, и разрывать его прокруткой незачем.
  const target = Number(btn.dataset.sec);
  let card = null;
  let best = Infinity;
  document.querySelectorAll('#clipsList .clip[data-event-sec]').forEach(node => {
    const diff = Math.abs(Number(node.dataset.eventSec) - target);
    if (diff < best) { best = diff; card = node; }
  });
  if (!card || best > 3) return;
  openStage(card.dataset.clipKey);
}
const _origUpdateDynamicI18n = window.updateDynamicI18n;
window.updateDynamicI18n = function() {
  if (typeof _origUpdateDynamicI18n === 'function') _origUpdateDynamicI18n();
  // Та же причина, что и выше: списка моментов и окна клипа нет на других
  // страницах, а смену языка они получают вместе со всеми.
  if (!document.getElementById('clipsList')) return;
  if (_lastMoments) renderMoments(_lastMoments);
  // Счётчик сцены собран из словаря («2 из 10»), а не из разметки: обход по
  // data-i18n до него не доходит.
  syncStage();
};

function esc(s) {
  return String(s).replace(/[&<>"]/g, ch =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[ch]));
}

/* ---------------- Готовые клипы ----------------
   Один прогон отдаёт до двух файлов на клип, и раньше оба шли плеерами в
   одной карточке — одинаково крупно, без ответа на единственный вопрос,
   который у человека есть: что из этого его формат. Теперь плеер ровно
   один, тот, который заказали; второй файл остаётся ссылкой в подвале. */

/* В результате приходит ступень, которая реально сработала, а не заказанный
   режим: при «Автоматически» это asd, smart, static или blur. Без подписей
   для них в карточке показывалось сырое техническое имя. */
const VERT_KEY = { off:'opt_raw_n', blur:'opt_blur_n', crop:'opt_crop_n', auto:'opt_auto_n',
                   layout:'js_rung_layout',
                   asd:'js_rung_asd', speakers:'js_rung_speakers',
                   static:'js_rung_static', smart:'js_rung_smart',
                   native:'js_native' };
const TEMPLATE_KEY = {
  webcam_screen:'js_tpl_webcam_screen',
  conference_speaker:'js_tpl_conference_speaker',
  speaker_focus:'js_tpl_speaker_focus',
  dual_people:'js_tpl_dual_people',
  group_overview:'js_tpl_group_overview',
  face_smart_crop:'js_tpl_face_smart_crop',
  smart_crop:'js_tpl_smart_crop',
  native:'js_native',
};
/* Источник бывает уже вертикальным — тогда второго файла нет и не должно
   быть: сам клип и есть версия 9:16. Без этой проверки успех показывался
   как «9:16 не вышло». */
function isNativeVertical(c) { return c.vertical_mode === 'native'; }
const SUB_KEY = { tiktok_classic:'opt_sub1_n', minimal_pop:'opt_sub2_n', neon_drop:'opt_sub3_n' };

function t(tr, key, fallback) { return tr[key] !== undefined ? tr[key] : fallback; }

/* Один и тот же словарь собирался в четырёх местах одинаковыми тремя
   строками. Цепочка запасных вариантов ru -> en -> выбранный. */
/* Строка из словаря по ключу. Раньше здесь было обращение прямо к словарю
   выбранного языка, без цепочки ru -> en -> выбранный: ключа, которого нет в
   этом языке, на экране было написано буквально «undefined». */
function tk(key, fallback) {
  const value = currentTr()[key];
  return value !== undefined ? value : (fallback !== undefined ? fallback : key);
}

function currentTr() {
  const lang = localStorage.getItem('ui_lang') || 'ru';
  return Object.assign({}, translations['ru'], translations['en'], translations[lang] || {});
}

/* Тайм-код момента в исходном стриме — по нему клип находится в VOD.
   create_clips кладёт в event_time готовую метку вида "1:50:00", но CLI и
   старые прогоны отдают секунды, поэтому принимаем оба вида. */
function clock(value) {
  if (typeof value === 'string' && value.indexOf(':') >= 0) return value;
  const s = Math.max(0, Math.round(+value || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  const mm = h ? String(m).padStart(2, '0') : String(m);
  return (h ? h + ':' : '') + mm + ':' + String(r).padStart(2, '0');
}

function renderVerdict(clips, tr, wantVertical) {
  const box = $('clipsVerdict');
  if (!box) return;
  const gotVertical = clips.some(c => c.vertical_url || isNativeVertical(c));
  const withSubs = clips.filter(c => c.subtitle_lines > 0);
  const chips = [];

  chips.push(`<span class="chip">${t(tr, 'js_clips_count', 'Клипов')} ${clips.length}</span>`);
  chips.push(`<span class="chip">${t(tr, 'js_verdict_fmt', 'Формат')} ` +
             `${gotVertical ? '9:16' : '16:9'}</span>`);

  // Режим кадрирования — фактический, а не запрошенный: auto умеет
  // откатиться на crop, и молчать об этом нечестно.
  // При native кадрировать было нечего, и чип про кадрирование только сбивал бы.
  const mode = (clips.find(c => c.vertical_mode && !isNativeVertical(c)) || {}).vertical_mode;
  if (gotVertical && mode) {
    chips.push(`<span class="chip">${t(tr, 'js_verdict_crop', 'Кадрирование')} ` +
               `${esc(t(tr, VERT_KEY[mode] || '', mode))}</span>`);
  }
  if (wantVertical && !gotVertical) {
    chips.push(`<span class="chip chip--warn">${t(tr, 'js_vert_failed', '9:16 не вышло')}</span>`);
  }

  const style = (withSubs.find(c => c.subtitle_style) || {}).subtitle_style;
  const styleName = style ? esc(t(tr, SUB_KEY[style] || '', style)) : '';
  chips.push(withSubs.length
    ? `<span class="chip">${t(tr, 'js_dl_subs', 'Субтитры')}` +
      `${styleName ? ' ' + styleName : ''}</span>`
    : `<span class="chip">${t(tr, 'js_no_subs', 'Без субтитров')}</span>`);

  box.innerHTML = chips.join('');
}

/* Ключ карточки в DOM. Порядковый номер для этого не годится: клипы приходят
   по одному и отсортированы по силе всплеска, поэтому новый сильный момент
   сдвигает все индексы — а на индексах висят id полей и записи в titleStyles.
   Ключ ведётся от candidate_id: у момента он один на весь прогон. */
function clipDomKey(c, fallback) {
  const raw = c.candidate_id || c.clip || c.url || '';
  if (!raw) return 'i' + fallback;
  let h = 5381;
  for (let i = 0; i < raw.length; i++) h = ((h << 5) + h + raw.charCodeAt(i)) | 0;
  return 'k' + (h >>> 0).toString(36);
}

/* Ссылка на файл клипа, готовая для атрибута src или href.

   Бывает двух видов. Путь /files/... — локальный инструмент: имена файлов с
   кириллицей и пробелами, и кодировать их обязательно. Полная ссылка
   https://... — подписанная ссылка хранилища: она уже закодирована, и
   повторное кодирование превращает % в %25, после чего подпись не сходится и
   хранилище отвечает 403. */
function mediaUrl(url) {
  if (!url) return '';
  return /^https?:\/\//i.test(url) ? url : encodeURI(url);
}

/* Подпись без строки запроса: подписанная ссылка меняется при каждом ответе
   сервера (в ней дата подписи), и сравнение целиком перерисовывало бы
   карточку вместе с играющим плеером на каждом опросе. */
function stablePart(url) {
  return (url || '').split('?')[0];
}

/* Какой файл показывает плеер карточки: вертикаль, если она есть. Нужен,
   чтобы попросить свежую ссылку именно на него. */
function fileIdOf(c) {
  const files = c.files || {};
  return files.vertical || files.horizontal || '';
}

/* Всё, что карточка рисует из ответа сервера. Совпали подписи — значит
   пересобирать нечего, и узел можно оставить нетронутым вместе с плеером,
   набранным названием и раскрытыми блоками. */
function clipSignature(c) {
  return [stablePart(c.url), stablePart(c.vertical_url), c.vertical_mode,
          c.vertical_confidence, c.vertical_template, c.vertical_reason,
          stablePart(c.subtitle_url), c.subtitle_style, c.subtitle_lines, c.duration_s,
          c.event_time, c.boundary_source, c.chat_rank, c.ml_rank,
          JSON.stringify(c.title_style || null), JSON.stringify(c.color_grade || null),
          c.title || c.clip || ''].join('|');
}

/* Момент, вошедший в оба топа, — это один файл на диске, показанный дважды.
   Всё, что пишется в файл (название, оформление заголовка, результат прожига),
   у обеих карточек обязано совпадать: иначе во второй человек видит устаревшее
   и вшивает не то. Карточки одного момента находятся по candidate_id. */
function twinCards(card) {
  const id = card && card.dataset.candidate;
  if (!id) return [];
  const sel = `#clipsList .clip[data-candidate="${(window.CSS && CSS.escape) ? CSS.escape(id) : id}"]`;
  return Array.from(document.querySelectorAll(sel)).filter(other => other !== card);
}

function isNonEmptyString(val) {
  return typeof val === 'string' && val.trim().length > 0 && val !== 'undefined' && val !== 'null';
}

function isValidClipUrl(url) {
  if (!isNonEmptyString(url)) return false;
  try {
    const d = decodeURI(url).trim();
    if (d === '' || d === 'undefined' || d === 'null') return false;
  } catch {}
  return true;
}

function storeClipData(c, i, runId = '') {
  if (!c) return;
  const currentRun = typeof CURRENT_RUN_ID !== 'undefined' ? CURRENT_RUN_ID : '';
  const effectiveRunId = c.run_id || runId || currentRun || '';
  const wide = c.url ? mediaUrl(c.url) : '';
  const vert = c.vertical_url ? mediaUrl(c.vertical_url) : '';
  const candId = c.candidate_id || '';
  const domKey = clipDomKey(c, i);
  const clipName = c.clip || '';

  const data = {
    url: wide,
    vertical_url: vert,
    subtitle_url: c.subtitle_url ? mediaUrl(c.subtitle_url) : '',
    candidate_id: candId,
    clip: clipName,
    run_id: effectiveRunId
  };

  // Поиск в кэше строго ограничиваем идентификатором прогона и клипа.
  // Никаких сохранений по чистому имени файла, чтобы не вернуть чужую версию из другого прогона.
  if (effectiveRunId) {
    if (candId) CLIP_STORE.set(`run:${effectiveRunId}:cand:${candId}`, data);
    if (domKey) CLIP_STORE.set(`run:${effectiveRunId}:key:${domKey}`, data);
    if (clipName) CLIP_STORE.set(`run:${effectiveRunId}:clip:${clipName}`, data);
  } else {
    if (candId) CLIP_STORE.set('cand:' + candId, data);
    if (domKey) CLIP_STORE.set('key:' + domKey, data);
  }
}

function recoverClipUrl(card) {
  if (!card) return null;
  const input = card.querySelector ? card.querySelector('.clip__title-input') : null;

  // 1. Постоянный атрибут исходной ссылки на самой карточке
  if (input && isValidClipUrl(input.dataset.origUrl)) {
    input.dataset.url = input.dataset.origUrl;
    return input.dataset.url;
  }

  // 2. Парная карточка того же момента (twinCards)
  const twins = typeof twinCards === 'function' ? twinCards(card) : [];
  for (const twin of twins) {
    const twinInput = twin.querySelector ? twin.querySelector('.clip__title-input') : null;
    if (twinInput) {
      if (isValidClipUrl(twinInput.dataset.url)) {
        if (input) input.dataset.url = twinInput.dataset.url;
        return twinInput.dataset.url;
      }
      if (isValidClipUrl(twinInput.dataset.origUrl)) {
        if (input) input.dataset.url = twinInput.dataset.origUrl;
        return twinInput.dataset.origUrl;
      }
    }
  }

  // 3. Сохранённые данные прогона в CLIP_STORE, строго по (run_id, clip_id / candidate_id)
  const currentRun = typeof CURRENT_RUN_ID !== 'undefined' ? CURRENT_RUN_ID : '';
  const runId = (card.dataset && card.dataset.runId) || (input && input.dataset && input.dataset.runId) || currentRun || '';
  const candId = (card.dataset && card.dataset.candidate) || (input && input.dataset && input.dataset.candidateId) || null;
  const clipKey = (card.dataset && card.dataset.clipKey) || (input && input.dataset && input.dataset.clipId) || null;

  if (runId) {
    if (candId && CLIP_STORE.has(`run:${runId}:cand:${candId}`)) {
      const item = CLIP_STORE.get(`run:${runId}:cand:${candId}`);
      if (isValidClipUrl(item.url)) {
        if (input) input.dataset.url = item.url;
        return item.url;
      }
    }
    if (clipKey && CLIP_STORE.has(`run:${runId}:key:${clipKey}`)) {
      const item = CLIP_STORE.get(`run:${runId}:key:${clipKey}`);
      if (isValidClipUrl(item.url)) {
        if (input) input.dataset.url = item.url;
        return item.url;
      }
    }
  } else {
    if (candId && CLIP_STORE.has('cand:' + candId)) {
      const item = CLIP_STORE.get('cand:' + candId);
      if (isValidClipUrl(item.url)) {
        if (input) input.dataset.url = item.url;
        return item.url;
      }
    }
    if (clipKey && CLIP_STORE.has('key:' + clipKey)) {
      const item = CLIP_STORE.get('key:' + clipKey);
      if (isValidClipUrl(item.url)) {
        if (input) input.dataset.url = item.url;
        return item.url;
      }
    }
  }

  // 4. Ссылки на 16:9 в DOM карточки (.clip__files a)
  if (card.querySelectorAll) {
    const files169 = card.querySelectorAll('.clip__files a');
    for (const a of files169) {
      if (a.textContent && a.textContent.includes('16:9')) {
        const href = a.getAttribute('href') || a.href;
        if (isValidClipUrl(href) && !href.includes('_vertical')) {
          if (input) input.dataset.url = href;
          return href;
        }
      }
    }
  }

  // Если достоверную исходную ссылку восстановить нельзя, не угадываем её
  // и возвращаем null: вызывающий код предложит обновить список клипов.
  return null;
}

const RANK_SRC = { chat: 'Чат', ml: 'ML' };

/* Имя файла для сохранения. Раньше в download уходило голое название без
   расширения, и браузер сохранял «Вынос базы» без .mp4. Расширение берётся из
   самой ссылки — форматов у клипа может быть несколько. */
function downloadName(title, url) {
  const base = String(title || '').trim() || 'clip';
  const ext = /\.([a-z0-9]{2,4})(?:[?#]|$)/i.exec(String(url || ''));
  return ext ? `${base}.${ext[1]}` : base;
}

function clipCard(c, i, tr, wantVertical, domKey = String(i), opts = {}) {
  // Раньше герой выводился из номера, а в групповом режиме номер считается
  // внутри своей группы — «сильнейший сигнал зрителей» доставался и первому
  // месту чата, и первому месту ML. Кто герой, теперь решает вызывающий.
  const hero = opts.hero !== undefined ? opts.hero : i === 0;
  // Имена файлов несут кириллицу и пробелы — путь обязан быть закодирован
  // и для плеера, и для ссылки на скачивание.
  const wide = mediaUrl(c.url);
  const vert = mediaUrl(c.vertical_url);
  const native = isNativeVertical(c);
  const isVertical = !!vert || native;
  // #t=0.1 просит браузер отмотать на кадр вглубь, иначе он рисует чёрный
  // прямоугольник вместо первого кадра.
  const main = (vert || wide) + '#t=0.1';
  const missed = wantVertical && !isVertical;

  // Метаданные грузит только герой. Остальные подтягивают первый кадр,
  // когда доедут до экрана (см. observeClipPlayers).
  const preload = hero ? 'metadata' : 'none';

  const facts = [
    `<span>${clock(c.event_time)} <b>${t(tr, 'js_timecode', 'в исходнике')}</b></span>`,
    `<span>${c.duration_s} ${t(tr, 'js_sec', 'с')}</span>`,
  ];
  if (c.subtitle_lines > 0) {
    facts.push(`<span>${c.subtitle_lines} ${t(tr, 'js_lines', 'строк')}</span>`);
  }
  if (missed) {
    facts.push(`<span class="clip__warn">${t(tr, 'js_vert_failed', '9:16 не вышло')}</span>`);
  }

  const rows = [];
  if (c.boundary_source) {
    rows.push([t(tr, 'js_bounds', 'Границы'), esc(c.boundary_source)]);
  }
  if (c.subtitle_lines > 0 && c.subtitle_style) {
    rows.push([t(tr, 'js_dl_subs', 'Субтитры'),
               esc(t(tr, SUB_KEY[c.subtitle_style] || '', c.subtitle_style))]);
  }
  if (isVertical && c.vertical_mode) {
    const conf = c.vertical_confidence
      ? ` · ${t(tr, 'js_conf', 'уверенность')} ${(+c.vertical_confidence).toFixed(2)}` : '';
    rows.push([t(tr, 'js_verdict_crop', 'Кадрирование'),
               esc(t(tr, VERT_KEY[c.vertical_mode] || '', c.vertical_mode)) + conf]);
  }
  if (isVertical && c.vertical_template) {
    rows.push([t(tr, 'js_template', 'Шаблон'),
               esc(t(tr, TEMPLATE_KEY[c.vertical_template] || '', c.vertical_template))]);
  }
  // Раскрывашка — нативный <details>, как и «оформление заголовка» ниже.
  // Раньше здесь стояла кнопка с aria-expanded, переключавшая класс на <dl>:
  // две соседние раскрывашки с одинаковым «+ / −» на экране вели себя
  // по-разному и в клавиатуре, и в печати, и в коде.
  const details = rows.length ? `
        <details class="disclosure clip__details">
          <summary>${t(tr, 'js_details', 'детали')}</summary>
          <dl class="clip__details-list">
            ${rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join('')}
          </dl>
        </details>` : '';

  // Подвал перечисляет всё, что прогон положил на диск, включая формат,
  // который не стал главным, — файл никуда не делся, просто не претендует
  // на плеер.
  // Кнопка отдаёт заказанный формат и называет его. Раньше она называлась
  // просто «Скачать», а первой ссылкой подвала шёл ровно тот же файл: два
  // одинаковых способа получить одно и то же и ни одной подсказки, чем они
  // отличаются. Теперь в подвале только то, чего кнопка не даёт.
  const mainUrl = vert || wide;
  const mainFmt = (vert || native) ? '9:16' : '16:9';
  const files = [];
  if (vert) files.push(`<a href="${wide}" download>${native ? '9:16' : '16:9'}</a>`);
  if (c.subtitle_url) {
    files.push(`<a href="${mediaUrl(c.subtitle_url)}" download>` +
               `${t(tr, 'js_dl_subs', 'Субтитры')}</a>`);
  }

  const crown = hero
    ? `<span class="clip__crown">${t(tr, 'js_top_moment', 'Сильнейший сигнал зрителей')}</span>` : '';
  const versionId = c.clip_version && c.clip_version.version_id;
  // Оценка спрашивает ровно то же, что экран обучения, и теми же словами —
  // список ступеней у них общий (clipGrades.js). Раньше здесь стояли голые
  // «0 1 2 3» без легенды и жаргонный «Инвалид»: понять, чем 2 отличается от
  // 3, можно было только у автора датасета.
  const rateQ = t(tr, 'js_rate_q', 'Насколько хорош этот момент?');
  const rating = versionId ? `
          <div class="clip__rating" data-candidate="${esc(c.candidate_id)}"
               data-version="${esc(versionId)}">
            <p class="clip__rating-label">${rateQ}</p>
            <div class="clip__rating-actions" role="radiogroup" aria-label="${esc(rateQ)}">
              ${GRADES.map(([value, label, key]) => `<label class="clip__grade">
                <input class="vh" type="radio" name="grade-${esc(domKey)}" value="${value}">
                <span>${esc(gradeLabel(value, t(tr, key, label)))}</span>
              </label>`).join('')}
            </div>
            <p class="clip__rating-hint">${t(tr, 'js_rate_hint', GRADE_HINT)}
              ${t(tr, 'js_rate_optional', 'Необязательно: на этот прогон оценка не влияет, она учит ранжирование.')}</p>
            <div class="clip__rating-status" aria-live="polite"></div>
          </div>` : '';

  const titleVal = c.title || c.clip || '';
  // Та же раскладка, что уйдёт в кадр при прожиге: верхний регистр и, для
  // длинного названия, две сбалансированные строки.
  const titleDisplay = formatTitleForOverlay(titleVal);
  const styleId = c.subtitle_style || 'tiktok_classic';
  const initialGrade = parseColorGrade(c.color_grade);
  // Состояние создаётся до шаблона, чтобы ручки и data-baked-grade начинали
  // с одного набора значений даже после уже выполненного прожига.
  titleStyleState(domKey, styleId, c.title_style);
  colorGradeState(domKey, initialGrade);
  const bakedGrade = initialGrade ? esc(JSON.stringify(initialGrade)) : '';

  // В групповом режиме нумерация идёт 1…N и снова 1…N. Без названия источника
  // на самом медальоне номер читается как сквозной, а он свой в каждом топе.
  const srcName = opts.source ? t(tr, 'js_rank_src_' + opts.source, RANK_SRC[opts.source]) : '';
  const rankLabel = srcName
    ? `${srcName}, ${t(tr, 'js_rank', 'Место')} ${i + 1}`
    : `${t(tr, 'js_rank', 'Место')} ${i + 1}`;

  // Тот же момент во втором топе: пересечение списков — это и есть ответ на
  // вопрос «модель выбрала то же самое или другое», и молчать о нём нельзя.
  const twin = opts.twin
    ? `<span class="clip__twin">${t(tr, 'js_also_in_' + opts.twin.source,
         opts.twin.source === 'ml' ? 'Также в топе ML' : 'Также в топе чата')} · #${opts.twin.rank}</span>`
    : '';

  const effectiveRunId = c.run_id || CURRENT_RUN_ID || '';
  return `<article class="clip${hero ? ' clip--hero' : ''}"
      data-clip-key="${esc(domKey)}"
      data-candidate="${esc(c.candidate_id || '')}"
      data-run-id="${esc(effectiveRunId)}"
      data-rank="${i + 1}" data-src-name="${esc(srcName)}"
      data-event-sec="${Math.round(toSeconds(c.event_time))}">
      <span class="clip__rank${srcName ? ' clip__rank--sourced' : ''}" aria-label="${esc(rankLabel)}">${i + 1}${
        srcName ? `<i class="clip__rank-src" aria-hidden="true">${esc(srcName)}</i>` : ''}</span>
      <div class="clip__body">
        <div class="clip__preview-box clip__preview-box--${isVertical ? 'v' : 'h'}" data-clip-id="${esc(domKey)}">
          <video class="clip__player clip__player--${isVertical ? 'v' : 'h'}"
                 data-file-id="${esc(fileIdOf(c))}"
                 data-baked-grade="${bakedGrade}"
                 controls playsinline preload="${preload}" src="${main}"></video>
          <div class="clip__title-overlay" data-style="${esc(c.subtitle_style || 'tiktok_classic')}" aria-hidden="true">
            <span class="clip__title-overlay-text">${esc(titleDisplay)}</span>
          </div>
        </div>
        <div class="clip__info">
          ${crown}${twin}
          <div class="clip__title-box">
            <label class="clip__title-label" for="cliptitle-${domKey}">
              ${t(tr, 'js_edit_title', 'Редактировать название')}
            </label>
            <div class="clip__title-row">
              <input type="text" id="cliptitle-${domKey}" class="clip__title-input"
                     value="${esc(titleVal)}"
                     placeholder="${t(tr, 'js_edit_title_ph', 'Название клипа...')}"
                     data-clip-id="${esc(domKey)}"
                     data-candidate-id="${esc(c.candidate_id || '')}"
                     data-run-id="${esc(effectiveRunId)}"
                     data-url="${wide}"
                     data-orig-url="${wide}"
                     data-vurl="${vert}"
                     data-sub="${mediaUrl(c.subtitle_url)}"
                     data-style="${esc(c.subtitle_style || '')}"
                     aria-label="${t(tr, 'js_edit_title', 'Редактировать название')}">
              <button type="button" class="btn btn--rerender"
                      data-clip-id="${esc(domKey)}"
                      title="${t(tr, 'js_burn_hint', 'Впечатает заголовок в видео и заменит текущий файл')}">
                ${t(tr, 'js_burn_btn', 'Вшить в MP4')}
              </button>
            </div>
            <div class="clip__title-status" aria-live="polite"></div>
            <button type="button" class="clip__restore hidden" data-clip-id="${esc(domKey)}">
              ${t(tr, 'js_restore_btn', 'Вернуть исходное видео')}
            </button>
            ${titleStyleControls(domKey, styleId, tr, c.title_style)}
            ${colorGradeControls(domKey, tr, initialGrade)}
            ${framingControls(domKey, c, tr)}
          </div>
          <div class="clip__facts">${facts.join('')}</div>
          <div class="clip__cta">
            <a class="btn btn--sm clip__download" href="${mainUrl}"
               download="${esc(downloadName(titleVal, mainUrl))}">
              ${t(tr, 'js_dl_169', 'Скачать')} ${mainFmt}</a>
          </div>
          ${c.description ? `<div class="clip__desc">
            <span class="clip__desc-label">${t(tr, 'js_desc_label', 'Описание для публикации')}</span>
            <span class="clip__desc-row">
              <output class="clip__desc-text">${esc(c.description)}</output>
              <button type="button" class="clip__desc-copy" data-text="${esc(c.description)}">
                ${t(tr, 'js_desc_copy', 'Скопировать')}</button>
            </span>
          </div>` : ''}${details}
          ${files.length ? `<div class="clip__files">${
            t(tr, 'js_files_more', 'ещё файлы')}: ${files.join('')}</div>` : ''}
          ${rating}
        </div>
      </div>
    </article>`;
}

/* Плитка дека. Сознательно не несёт ни одного контрола карточки: название,
   оформление, прожиг и оценка живут в одном месте — в самой карточке, — и
   второй копии, которую пришлось бы синхронизировать, здесь нет. Плитка
   отвечает на один вопрос: который из клипов открыть следующим, — поэтому в
   ней ровно то, по чему клип узнают: кадр, место, тайм-код, длина, название.

   Кадр не проигрывается по наведению. Десяток автозапусков — это десяток
   скачиваний ради украшения, и на сенсорном экране наведения всё равно нет:
   первый кадр показывается всем одинаково, видео играет на сцене. */
function clipTile(c, i, tr, wantVertical, domKey = String(i), opts = {}) {
  const hero = opts.hero !== undefined ? opts.hero : i === 0;
  const wide = mediaUrl(c.url);
  const vert = mediaUrl(c.vertical_url);
  const native = isNativeVertical(c);
  const isVertical = !!vert || native;
  const main = (vert || wide) + '#t=0.1';
  const missed = wantVertical && !isVertical;
  const titleVal = c.title || c.clip || '';

  const srcName = opts.source ? t(tr, 'js_rank_src_' + opts.source, RANK_SRC[opts.source]) : '';
  const rankLabel = srcName
    ? `${srcName}, ${t(tr, 'js_rank', 'Место')} ${i + 1}`
    : `${t(tr, 'js_rank', 'Место')} ${i + 1}`;
  // Кнопке нужно имя, которое читается в отрыве от плитки: в списке ссылок
  // «Открыть» двадцать раз подряд не говорит ничего.
  const openLabel = t(tr, 'js_tile_open', 'Открыть: {rank}')
    .replace('{rank}', rankLabel) + (titleVal ? `. ${titleVal}` : '');

  const marks = [];
  if (opts.twin) {
    marks.push(`<span class="cliptile__mark">${t(tr, 'js_also_in_' + opts.twin.source,
      opts.twin.source === 'ml' ? 'Также в топе ML' : 'Также в топе чата')}</span>`);
  }
  if (missed) {
    marks.push(`<span class="cliptile__mark cliptile__mark--warn">${
      t(tr, 'js_vert_failed', '9:16 не вышло')}</span>`);
  }

  return `<button type="button" class="cliptile${hero ? ' cliptile--top' : ''}"
      data-clip-key="${esc(domKey)}"
      data-rank="${i + 1}" data-src-name="${esc(srcName)}"
      aria-label="${esc(openLabel)}">
      <span class="cliptile__frame cliptile__frame--${isVertical ? 'v' : 'h'}">
        <video class="cliptile__still" preload="none" muted playsinline
               data-file-id="${esc(fileIdOf(c))}"
               tabindex="-1" src="${main}"></video>
      </span>
      <span class="cliptile__rank${hero ? ' cliptile__rank--top' : ''}" aria-hidden="true">${i + 1}</span>
      <span class="cliptile__body">
        <span class="cliptile__name">${esc(titleVal)}</span>
        <span class="cliptile__meta" aria-hidden="true">
          <span>${clock(c.event_time)}</span>
          <span>${c.duration_s} ${t(tr, 'js_sec', 'с')}</span>
          ${srcName ? `<span class="cliptile__src">${esc(srcName)}</span>` : ''}
        </span>
        ${marks.join('')}
      </span>
    </button>`;
}

/* Ниже сгиба может лежать десяток плееров. Первый кадр каждого стоит запроса
   к серверу, поэтому запрашивается он не раньше, чем плитка появится на
   экране. Карточки сцены под наблюдение тоже попадают, но пока окно закрыто,
   они внутри <dialog> и на экране не появляются — кадр им грузит openStage. */
function observeClipPlayers() {
  const SEL = '.clip__player[preload=none], .cliptile__still[preload=none]';
  if (!('IntersectionObserver' in window)) {
    document.querySelectorAll(SEL).forEach(v => { v.preload = 'metadata'; v.load(); });
    return;
  }
  const io = new IntersectionObserver((entries, obs) => {
    entries.forEach(e => {
      if (!e.isIntersecting) return;
      e.target.preload = 'metadata';
      e.target.load();
      obs.unobserve(e.target);
    });
  }, { rootMargin: '200px' });
  document.querySelectorAll(SEL).forEach(v => io.observe(v));
}

/* Шапка группы. Заголовки и пояснения были написаны строками прямо в разметке
   и мимо словаря — на английской локали блок выходил наполовину русским.
   Количество подставляется в {n}: порядок слов в переводе не наш. */
const GROUP_TEXT = {
  chat: ['js_group_chat', 'Топ-{n} чата',
         'js_group_chat_note', 'Самые сильные пики реакции зрителей.'],
  ml: ['js_group_ml', 'Топ-{n} ML',
       'js_group_ml_note', 'Модель пересортировала тот же пул моментов по их клиповому потенциалу.'],
};

function groupHead(tr, source, count) {
  const [titleKey, titleRu, noteKey, noteRu] = GROUP_TEXT[source];
  return { html: `<div class="clips__group">
        <h3>${esc(t(tr, titleKey, titleRu).replace('{n}', count))}</h3>
        <p>${esc(t(tr, noteKey, noteRu))}</p>
      </div>` };
}

/* Список собирается по частям: сервер публикует каждый клип, как только тот
   дописан на диск, и renderClips вызывается заново на каждое пополнение.
   Раньше на каждый вызов список перезаписывался через innerHTML — вместе с
   ним обрывалось воспроизведение, пропадало набранное название и схлопывались
   раскрытые блоки. Поэтому узлы не пересобираются, а сверяются по ключу:
   существующая карточка остаётся тем же самым узлом.

   Пересобрать её можно ровно в одном случае: прогон реально изменил данные
   (подписи разошлись) И человек в ней ещё ничего не правил. Иначе правка
   уехала бы вместе со старым DOM. */
function reconcileClips(list, entries) {
  // Текстовые узлы от прежних innerHTML сбили бы расстановку по порядку.
  Array.from(list.childNodes).forEach(n => { if (n.nodeType !== 1) n.remove(); });

  // Подпись ставит сборщик, а не шаблон. Раньше её писала разметка карточки, и
  // писала не ту: в data-clip-sig уходил один clipSignature, а сравнивался он
  // с clipSignature + opts. Совпасть они не могли никогда, поэтому «пересобрать
  // только если данные изменились» на деле пересобирало каждую нетронутую
  // карточку на каждом пополнении списка — вместе с её плеером.
  const make = (html, sig) => {
    const holder = document.createElement('div');
    holder.innerHTML = html.trim();
    const node = holder.firstElementChild;
    if (node && sig !== undefined) node.dataset.clipSig = sig;
    return node;
  };

  const alive = new Map();
  for (const node of Array.from(list.children)) {
    const key = node.dataset.clipKey;
    if (key && !alive.has(key)) alive.set(key, node);
  }

  const order = [];
  const fresh = [];
  for (const entry of entries) {
    let node = entry.key ? alive.get(entry.key) : null;
    if (node) {
      alive.delete(entry.key);
      if (node.dataset.clipSig !== entry.sig && node.dataset.touched !== '1') {
        const next = make(entry.html, entry.sig);
        if (next) { node.replaceWith(next); node = next; fresh.push(next); }
      }
    } else {
      node = make(entry.html, entry.sig);
      if (!node) continue;
      if (entry.key) fresh.push(node);
    }
    order.push(node);
  }

  for (const node of Array.from(list.children)) {
    if (order.indexOf(node) < 0) node.remove();
  }
  // Узел, уже стоящий на своём месте, не трогаем: перенос играющего <video>
  // по дереву стоит перезапуска буфера.
  let ref = list.firstChild;
  for (const node of order) {
    if (ref === node) { ref = node.nextSibling; continue; }
    list.insertBefore(node, ref);
  }
  return fresh;
}

function renderClips(clips, partial) {
  show('clips-section');
  const tr = currentTr();
  const wantVertical = LAST_VERTICAL && LAST_VERTICAL !== 'off';

  // Сохраняем исходные данные клипов для восстановления повреждённых карточек
  const curRun = CURRENT_RUN_ID || '';
  (clips || []).forEach((c, i) => storeClipData(c, i, curRun));

  // Пока нарезка идёт, итог не показывается: он подводит черту («столько-то
  // клипов, столько-то с субтитрами»), а черта по половине работы — враньё.
  // Сами карточки при этом видны сразу, ради чего всё и делалось.
  if (partial) $('clipsVerdict').innerHTML = '';
  else renderVerdict(clips, tr, wantVertical);

  // Заголовки групп состояния не несут и собираются заново каждый раз — у них
  // нет ключа. Карточки ключ имеют, и именно он их и бережёт.
  //
  // Список собирается один, а раскладывается в два места: в дек плитками и на
  // сцену карточками. Ключ у плитки и у её карточки общий — на нём держится и
  // открытие окна, и обновление названия в плитке после правки.
  const entries = [];
  const clipEntry = (c, rank, key, opts) => ({ key, clip: c, rank, opts: opts || {} });

  // Клипы приходят отсортированными по силе всплеска, так что первый — не
  // первый по времени, а самый сильный. Он и получает место героя.
  if (clips.some(c => c.ranking_mode === 'chat_ml_union')) {
    // Ранг выставляется бэкендом только тем клипам, что реально вошли в
    // соответствующий топ (baseline/reranked_top всегда целиком в selected),
    // так что длина каждой группы — это N без дополнительного среза.
    const chatClips = clips.filter(c => c.chat_rank != null).sort((a,b) => a.chat_rank - b.chat_rank);
    const mlClips = clips.filter(c => c.ml_rank != null).sort((a,b) => a.ml_rank - b.ml_rank);

    // Оба топа режут один и тот же пул, поэтому момент может оказаться в обоих.
    // Место в чужом списке — главное, что говорит эта пара групп, и оно
    // проставляется обеим карточкам бейджем.
    const chatRank = new Map();
    chatClips.forEach(c => { if (c.candidate_id) chatRank.set(c.candidate_id, c.chat_rank); });
    const mlRank = new Map();
    mlClips.forEach(c => { if (c.candidate_id) mlRank.set(c.candidate_id, c.ml_rank); });

    entries.push(groupHead(tr, 'chat', chatClips.length));
    chatClips.forEach((c, i) => entries.push(clipEntry(c, c.chat_rank - 1,
      'chat-' + clipDomKey(c, i), {
        // Корона говорит «сильнейший сигнал зрителей» — это ровно то, чем
        // ранжирует чат. В топе ML её быть не должно.
        hero: c.chat_rank === 1,
        source: 'chat',
        twin: mlRank.has(c.candidate_id) ? { source: 'ml', rank: mlRank.get(c.candidate_id) } : null,
      })));

    entries.push(groupHead(tr, 'ml', mlClips.length));
    mlClips.forEach((c, i) => {
      const key = 'ml-' + clipDomKey(c, i);
      // Оформление заголовка уходит в один и тот же файл, значит оно у пары
      // общее: обе карточки получают один объект значений, и правка ручки в
      // любой из них меняет обе. Связываем только на первом появлении карточки:
      // позже у неё уже есть состояние, и перезаписать его значит стереть
      // настройку, которую человек мог успеть сделать.
      if (chatRank.has(c.candidate_id) && !titleStyles.has(key)) {
        const shared = titleStyleState('chat-' + clipDomKey(c, i),
                                       c.subtitle_style || 'tiktok_classic', c.title_style);
        if (shared) titleStyles.set(key, shared);
      }
      if (chatRank.has(c.candidate_id) && !colorGrades.has(key)) {
        const shared = colorGradeState('chat-' + clipDomKey(c, i), c.color_grade);
        if (shared) colorGrades.set(key, shared);
      }
      entries.push(clipEntry(c, c.ml_rank - 1, key, {
        hero: false,
        source: 'ml',
        twin: chatRank.has(c.candidate_id)
          ? { source: 'chat', rank: chatRank.get(c.candidate_id) } : null,
      }));
    });
  } else {
    clips.forEach((c, i) => entries.push(clipEntry(c, i, clipDomKey(c, i))));
  }

  // Одна подпись на плитку и карточку: opts входит в неё, потому что место в
  // чужом топе приходит отдельным клипом позже, и узел, отрисованный до этого,
  // обязан пересобраться с бейджем.
  const cards = [];
  const tiles = [];
  for (const entry of entries) {
    if (!entry.key) { tiles.push(entry); continue; }   // заголовок группы — только в деке
    const { clip, rank, key, opts } = entry;
    const sig = clipSignature(clip) + '|' + JSON.stringify(opts);
    cards.push({ key, sig, html: clipCard(clip, rank, tr, wantVertical, key, opts) });
    tiles.push({ key, sig, html: clipTile(clip, rank, tr, wantVertical, key, opts) });
  }

  // Ширина колонки зависит от пропорции кадров, а она в прогоне одна на всех.
  // Считаем по большинству: даже когда 9:16 вышел не у каждого клипа, колонку
  // задаёт тот формат, которого в деке больше.
  const deck = $('clipDeck');
  const verticalCount = clips.filter(c => c.vertical_url || isNativeVertical(c)).length;
  deck.classList.toggle('clipdeck--v', verticalCount * 2 > clips.length);
  deck.classList.toggle('clipdeck--h', verticalCount * 2 <= clips.length);

  const fresh = reconcileClips($('clipsList'), cards);
  reconcileClips(deck, tiles);
  STAGE_KEYS = cards.map(entry => entry.key);
  // Порядок и состав могли измениться, а сцена держит ключ: пересобранная
  // карточка приходит скрытой, и показать её заново обязан именно этот вызов.
  syncStage();
  observeClipPlayers();
  // Оформление заголовка применяется сразу после вставки: до этого карточка
  // показывала бы умолчания профиля вместо выбранного оформления. Уже стоящим
  // карточкам оно применено при их появлении — повторять нечего.
  fresh.forEach(card => {
    applyTitlePreview(card);
    applyColorPreview(card);
  });
}

/* ---------------- Сцена: одна карточка крупно ----------------
   Карточки лежат в #clipsList все сразу и все, кроме активной, помечены
   hidden. Это не «список, из которого вынимают», а «стопка, в которой видна
   верхняя»: переносить <video> по дереву нельзя — браузер на этом перезапускает
   буфер, а вместе с ним и воспроизведение. */

function stageCard(key) {
  if (!key) return null;
  const safe = (window.CSS && CSS.escape) ? CSS.escape(key) : key;
  return document.querySelector(`#clipsList .clip[data-clip-key="${safe}"]`);
}

function stageTile(key) {
  if (!key) return null;
  const safe = (window.CSS && CSS.escape) ? CSS.escape(key) : key;
  return document.querySelector(`#clipDeck .cliptile[data-clip-key="${safe}"]`);
}

/* Видимость, шапка и кнопки листания — от одного источника, чтобы состояние
   окна не расползлось по вызывающим. */
function syncStage() {
  const dialog = $('clipStage');
  if (!dialog) return;
  if (STAGE_KEY && STAGE_KEYS.indexOf(STAGE_KEY) < 0) STAGE_KEY = null;

  document.querySelectorAll('#clipsList .clip').forEach(card => {
    card.hidden = card.dataset.clipKey !== STAGE_KEY;
  });
  document.querySelectorAll('#clipDeck .cliptile').forEach(tile => {
    tile.classList.toggle('is-open', tile.dataset.clipKey === STAGE_KEY);
  });

  // Прогон мог отдать последний клип, пока окно открыто на предпоследнем:
  // счётчик обязан догнать, иначе он врёт про «3 из 3».
  const tr = currentTr();
  const at = STAGE_KEYS.indexOf(STAGE_KEY);
  const card = stageCard(STAGE_KEY);
  const count = $('clipStageCount');
  if (count) {
    // Полоса объявляется читалке (aria-live), и записывать в неё то же самое
    // значит повторять «2 из 10» на каждом доехавшем клипе.
    const text = at < 0 ? '' : t(tr, 'js_stage_count', '{i} из {n}')
      .replace('{i}', at + 1).replace('{n}', STAGE_KEYS.length);
    if (count.textContent !== text) count.textContent = text;
  }
  // Имя окна читалке: номер в шапке говорит «второй из десяти», а место в
  // топе и название клипа — что именно открыли.
  if (card) {
    const src = card.dataset.srcName ? card.dataset.srcName + ', ' : '';
    const field = card.querySelector('.clip__title-input');
    const name = field ? field.value.trim() : '';
    dialog.setAttribute('aria-label',
      `${src}${t(tr, 'js_rank', 'Место')} ${card.dataset.rank || ''}${name ? '. ' + name : ''}`);
  } else {
    dialog.removeAttribute('aria-label');
  }
  // Листание по кругу: на десяти клипах упереться в край и не понять, почему
  // кнопка перестала работать, — хуже, чем вернуться к первому.
  const single = STAGE_KEYS.length < 2;
  ['clipStagePrev', 'clipStageNext'].forEach(id => {
    const btn = $(id);
    if (btn) btn.disabled = single;
  });

  if (dialog.open && !card) closeStage();
}

function openStage(key) {
  const dialog = $('clipStage');
  const card = stageCard(key);
  if (!dialog || !card) return;

  STAGE_KEY = key;
  syncStage();
  // showModal даёт ловушку фокуса, Esc и inert для фона даром. Если его нет
  // (браузер старше поддержки <dialog>), окно открывается обычным блоком под
  // деком: не так удобно, но клип по-прежнему достижим.
  if (!dialog.open) {
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
  }

  // Кадр карточки до этого момента не запрашивался: внутри закрытого окна она
  // на экране не появляется, и наблюдатель до неё не доходит.
  const player = card.querySelector('.clip__player');
  if (player && player.preload === 'none') { player.preload = 'metadata'; player.load(); }
  // Кегль превью заголовка ведётся от измеренной ширины плеера, а измерить её
  // можно только после того, как карточка показана.
  applyTitlePreview(card);
  const body = dialog.querySelector('.clips');
  if (body) body.scrollTop = 0;
}

function stopStagePlayer() {
  const card = stageCard(STAGE_KEY);
  const player = card && card.querySelector('.clip__player');
  if (player && !player.paused) player.pause();
}

/* Esc закрывает <dialog> сам, кнопка — через close(). Разбирать оба пути в
   двух местах значит однажды забыть в одном из них поставить плеер на паузу,
   поэтому уборка живёт в обработчике close, а здесь только просьба закрыться. */
function closeStage() {
  const dialog = $('clipStage');
  if (!dialog) return;
  if (dialog.open && typeof dialog.close === 'function') dialog.close();
  else { dialog.removeAttribute('open'); releaseStage(); }
}

function releaseStage() {
  stopStagePlayer();
  // В деке на двадцать плиток вернувшийся взгляд теряет место, откуда ушёл.
  // Подсветка держится ровно столько, сколько нужно, чтобы его найти.
  const tile = stageTile(STAGE_KEY);
  STAGE_KEY = null;
  syncStage();
  if (!tile) return;
  tile.classList.add('is-flashed');
  setTimeout(() => tile.classList.remove('is-flashed'), 1200);
}

function stepStage(delta) {
  if (STAGE_KEYS.length < 2) return;
  const at = STAGE_KEYS.indexOf(STAGE_KEY);
  if (at < 0) return;
  stopStagePlayer();
  const next = (at + delta + STAGE_KEYS.length) % STAGE_KEYS.length;
  openStage(STAGE_KEYS[next]);
}

function handleTileClick(e) {
  const tile = e.target.closest('.cliptile');
  if (!tile) return;
  openStage(tile.dataset.clipKey);
}

function handleStageClick(e) {
  if (e.target.closest('#clipStageClose')) { closeStage(); return; }
  if (e.target.closest('#clipStagePrev')) { stepStage(-1); return; }
  if (e.target.closest('#clipStageNext')) { stepStage(1); return; }
  // Клик мимо окна: у <dialog> фон — это сам элемент, и попадание по нему
  // отличается от попадания по содержимому только координатами.
  const dialog = $('clipStage');
  if (dialog && dialog.open && e.target === dialog) {
    const box = dialog.getBoundingClientRect();
    const outside = e.clientX < box.left || e.clientX > box.right ||
                    e.clientY < box.top || e.clientY > box.bottom;
    if (outside) closeStage();
  }
}

/* Стрелки листают, но только когда фокус не в поле: у ползунка и у текстового
   поля стрелки — это собственное управление, и отнимать их нельзя. */
function handleStageKeydown(e) {
  const dialog = $('clipStage');
  if (!dialog || !dialog.open) return;
  if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
  if (!e.target || !e.target.closest) return;
  if (e.target.closest('input, textarea, select, video, [contenteditable=""], [contenteditable=true]')) return;
  e.preventDefault();
  stepStage(e.key === 'ArrowLeft' ? -1 : 1);
}

/* Название правят в карточке, а ищут клип по плитке: разойтись им нельзя. */
function syncTileTitle(card) {
  const tile = stageTile(card && card.dataset.clipKey);
  const input = card && card.querySelector('.clip__title-input');
  if (!tile || !input) return;
  const name = tile.querySelector('.cliptile__name');
  if (name) name.textContent = input.value.trim();
  // Плитка пересобирается по подписи серверных полей, а правка живёт только в
  // DOM: без этой метки следующее пополнение списка вернуло бы старое имя.
  tile.dataset.touched = '1';
}

function markTileBurned(card, tr) {
  const tile = stageTile(card && card.dataset.clipKey);
  if (!tile || tile.querySelector('.cliptile__mark--burned')) return;
  const body = tile.querySelector('.cliptile__body');
  if (!body) return;
  const mark = document.createElement('span');
  mark.className = 'cliptile__mark cliptile__mark--burned';
  mark.textContent = t(tr, 'js_tile_burned', 'заголовок вшит');
  body.appendChild(mark);
  tile.dataset.touched = '1';
}

function unmarkTileBurned(card) {
  const tile = stageTile(card && card.dataset.clipKey);
  const mark = tile && tile.querySelector('.cliptile__mark--burned');
  if (mark) mark.remove();
}

// Раскрытие деталей больше не нуждается в обработчике: <details> открывается
// сам, переживает пересборку карточки и печатается раскрытым.

/* Оценка ставится переключателем, а не кнопкой, поэтому и слушается change:
   по клику на подпись событие приходит от <span>, и до input по нему не
   добраться. Заодно радиогруппа сама несёт «что выбрано» — раньше выбор
   держался классом, и читалке он не говорил ничего. */
async function saveClipRating(e) {
  const choice = e.target.closest('.clip__rating input[type=radio]');
  if (!choice) return;
  const box = choice.closest('.clip__rating');
  const status = box && box.querySelector('.clip__rating-status');
  const tr = currentTr();
  if (!box || !CURRENT_RUN_ID) {
    if (status) status.textContent = t(tr, 'js_rate_no_run', 'Не удалось связать оценку с запуском.');
    return;
  }
  const raw = choice.value;
  const payload = raw === 'invalid'
    ? {relevance: null, review_status: 'invalid', issue_tags: ['technical_error'], note: ''}
    : {relevance: Number(raw), review_status: 'graded', issue_tags: [], note: ''};
  const group = Array.from(box.querySelectorAll('input[type=radio]'));
  group.forEach(input => { input.disabled = true; });
  if (status) status.textContent = t(tr, 'js_rate_saving', 'Сохраняю…');
  try {
    const url = `/api/runs/${encodeURIComponent(CURRENT_RUN_ID)}/candidates/` +
      `${encodeURIComponent(box.dataset.candidate)}/versions/${encodeURIComponent(box.dataset.version)}/ratings`;
    const response = await fetch(url, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
    const named = GRADES.find(([value]) => value === raw) || [raw, raw, ''];
    const saved = `${t(tr, 'js_rate_saved', 'Сохранено')}: ` +
                  gradeLabel(named[0], t(tr, named[2], named[1]));
    // Тот же момент может стоять в обоих топах (две карточки, один кандидат) —
    // оценка у них общая, и выбор обязан встать в обеих.
    document.querySelectorAll('.clip__rating').forEach(other => {
      if (other.dataset.candidate !== box.dataset.candidate ||
          other.dataset.version !== box.dataset.version) return;
      other.querySelectorAll('input[type=radio]').forEach(input => {
        input.checked = input.value === raw;
      });
      const message = other.querySelector('.clip__rating-status');
      if (message) message.textContent = saved;
      const twinCard = other.closest('.clip');
      if (twinCard) twinCard.dataset.touched = '1';
    });
  } catch (error) {
    if (status) {
      status.textContent = `${t(tr, 'js_rate_failed', 'Оценка не сохранена')}: ` +
        t(tr, 'js_rate_retry', 'попробуйте ещё раз.');
      status.title = error.message || String(error);
    }
    // Запрос не дошёл — значит и выбор не состоялся. Оставить точку на кнопке
    // значило бы показать сохранённой оценку, которой на сервере нет.
    choice.checked = false;
  } finally {
    group.forEach(input => { input.disabled = false; });
  }
}


/* Ручки оформления заголовка.

   Числа здесь — те же единицы холста, что уходят в ASS: кегль множителем к
   кеглю профиля, обводка и тень в единицах холста, длительность в секундах.
   Границы берутся из ответа сервера, чтобы ползунок не обещал того, что сервер
   не примет. */
function titleStyleState(domKey, styleId, initial = null) {
  if (!titleStyles.has(domKey)) {
    const base = defaultsFor(titleStyleMeta, styleId);
    if (!base) return null;
    // Запомненное оформление применяется к новым карточкам: подбирать его
    // заново на каждый клип — ровно та работа, ради которой ручки и сделаны.
    if (typeof initial === 'string') {
      try { initial = JSON.parse(initial); } catch { initial = null; }
    }
    titleStyles.set(domKey, Object.assign(base, recallStyle() || {},
      initial && typeof initial === 'object' ? initial : {}));
  }
  return titleStyles.get(domKey);
}

function positionLabel(tr, id) {
  if (id === 'top') return t(tr, 'js_title_pos_top', 'Сверху');
  if (id === 'bottom') return t(tr, 'js_title_pos_bottom', 'Снизу');
  return t(tr, 'js_title_pos_center', 'Центр');
}

function knobBounds(name, fallbackMin, fallbackMax) {
  const bounds = (titleStyleMeta && titleStyleMeta.bounds && titleStyleMeta.bounds[name]) || {};
  return {
    min: bounds.min !== undefined ? bounds.min : fallbackMin,
    max: bounds.max !== undefined ? bounds.max : fallbackMax,
  };
}

function titleStyleControls(domKey, styleId, tr, initial = null) {
  const values = titleStyleState(domKey, styleId, initial);
  if (!values) return '';   // сервер не ответил — карточка просто без ручек
  const size = knobBounds('size', 0.6, 1.8);
  const outline = knobBounds('outline', 0, 16);
  const shadow = knobBounds('shadow', 0, 16);
  const duration = knobBounds('duration', 0.5, 8);
  const radius = knobBounds('plate_radius', 0, 48);
  const positions = [
    ['top', t(tr, 'js_title_pos_top', 'Сверху')],
    ['center', t(tr, 'js_title_pos_center', 'Центр')],
    ['bottom', t(tr, 'js_title_pos_bottom', 'Снизу')],
  ];

  return `<details class="disclosure clip__style" data-clip-id="${esc(domKey)}">
      <summary>
        <span>${t(tr, 'js_title_style', 'Оформление заголовка')}</span>
        <span class="clip__style-state">
          <i class="clip__style-swatch" data-sum="colour"
             style="background:${esc(values.colour)}" aria-hidden="true"></i>
          <span data-sum="size">×${values.size.toFixed(2)}</span>
          <span data-sum="position">${esc(positionLabel(tr, values.position))}</span>
          <span data-sum="mode">${values.mode === 'static'
            ? t(tr, 'js_title_mode_static', 'Постоянный')
            : t(tr, 'js_title_mode_intro', 'В начале')}</span>
        </span>
      </summary>
      <div class="clip__style-grid">
        <div class="clip__knob clip__knob--wide">
          <span>${t(tr, 'js_title_mode', 'Режим заголовка')}</span>
          <div class="clip__mode" role="group"
               aria-label="${t(tr, 'js_title_mode', 'Режим заголовка')}">
            <button type="button" data-mode="intro"
                    aria-pressed="${values.mode !== 'static'}">
              ${t(tr, 'js_title_mode_intro', 'В начале')}
            </button>
            <button type="button" data-mode="static"
                    aria-pressed="${values.mode === 'static'}">
              ${t(tr, 'js_title_mode_static', 'Постоянный')}
            </button>
          </div>
        </div>
        <label class="clip__knob">
          <span>${t(tr, 'js_title_colour', 'Цвет текста')}</span>
          <input type="color" data-knob="colour" value="${esc(values.colour)}">
        </label>
        <label class="clip__knob">
          <span>${t(tr, 'js_title_size', 'Кегль')} <b data-out="size">×${values.size.toFixed(2)}</b></span>
          <input type="range" data-knob="size" min="${size.min}" max="${size.max}" step="0.05"
                 value="${values.size}">
        </label>
        <label class="clip__knob">
          <span>${t(tr, 'js_title_outline', 'Обводка')} <b data-out="outline">${values.outline}</b></span>
          <input type="range" data-knob="outline" min="${outline.min}" max="${outline.max}" step="1"
                 value="${values.outline}">
        </label>
        <label class="clip__knob">
          <span>${t(tr, 'js_title_shadow', 'Тень')} <b data-out="shadow">${values.shadow}</b></span>
          <input type="range" data-knob="shadow" min="${shadow.min}" max="${shadow.max}" step="1"
                 value="${values.shadow}">
        </label>
        <label class="clip__knob">
          <span>${t(tr, 'js_title_duration', 'Держится в кадре')}
                <b data-out="duration">${values.duration.toFixed(1)} ${t(tr, 'js_sec', 'с')}</b></span>
          <input type="range" data-knob="duration" min="${duration.min}" max="${duration.max}" step="0.5"
                 value="${values.duration}" ${values.mode === 'static' ? 'disabled' : ''}>
        </label>
        <div class="clip__knob">
          <span>${t(tr, 'js_title_position', 'Положение в кадре')}</span>
          <div class="clip__pos">
            ${positions.map(([id, label]) => `<button type="button" data-pos="${id}"
                aria-pressed="${values.position === id}">${esc(label)}</button>`).join('')}
          </div>
        </div>
        <label class="clip__knob clip__knob--row">
          <input type="checkbox" data-knob="plate" ${values.plate ? 'checked' : ''}>
          <span>${t(tr, 'js_title_plate', 'Подложка под текстом')}</span>
        </label>
        <label class="clip__knob">
          <span>${t(tr, 'js_title_plate_colour', 'Цвет подложки')}</span>
          <input type="color" data-knob="plate_colour" value="${esc(values.plate_colour)}">
        </label>
        <label class="clip__knob">
          <span>${t(tr, 'js_title_plate_alpha', 'Плотность подложки')}
                <b data-out="plate_alpha">${Math.round(values.plate_alpha * 100)}%</b></span>
          <input type="range" data-knob="plate_alpha" min="0" max="1" step="0.05"
                 value="${values.plate_alpha}">
        </label>
        <label class="clip__knob">
          <span>${t(tr, 'js_title_plate_radius', 'Скругление углов')}
                <b data-out="plate_radius">${values.plate_radius}</b></span>
          <input type="range" data-knob="plate_radius" min="${radius.min}" max="${radius.max}"
                 step="2" value="${values.plate_radius}">
        </label>
        <p class="clip__style-note">
          ${t(tr, 'js_title_plate_note',
              'Подложка рисуется одной ровной плашкой под всем заголовком: она измеряется по реально нарисованному тексту, поэтому обводка сохраняется.')}
        </p>
        <button type="button" class="clip__style-reset clip__title-reset">
          ${t(tr, 'js_title_reset', 'Вернуть как в профиле')}
        </button>
      </div>
    </details>`;
}

/* Цветокор живёт отдельно по каждому файлу. В отличие от оформления
   заголовка он не запоминается как глобальный пресет: случайно перенести
   экспозицию одного фрагмента на весь прогон было бы слишком легко. */
function colorGradeState(domKey, initial = null) {
  if (!colorGrades.has(domKey)) {
    const base = colorDefaults(titleStyleMeta);
    if (!base) return null;
    colorGrades.set(domKey, Object.assign(base, parseColorGrade(initial) || {}));
  }
  return colorGrades.get(domKey);
}

function colorBound(name, fallbackMin, fallbackMax) {
  const all = titleStyleMeta && titleStyleMeta.color_grade && titleStyleMeta.color_grade.bounds;
  const bounds = (all && all[name]) || {};
  return {
    min: bounds.min !== undefined ? bounds.min : fallbackMin,
    max: bounds.max !== undefined ? bounds.max : fallbackMax,
  };
}

function signed(value) {
  const number = Number(value) || 0;
  return `${number > 0 ? '+' : ''}${number.toFixed(2)}`;
}

function colorGradeControls(domKey, tr, initial = null) {
  const values = colorGradeState(domKey, initial);
  if (!values) return '';
  const brightness = colorBound('brightness', -0.5, 0.5);
  const contrast = colorBound('contrast', 0.5, 2);
  const saturation = colorBound('saturation', 0, 3);
  const gamma = colorBound('gamma', 0.5, 2);
  return `<details class="disclosure clip__style clip__color" data-clip-id="${esc(domKey)}">
      <summary>
        <span>${t(tr, 'js_color_grade', 'Цветокор')}</span>
        <span class="clip__style-state">
          <span>B <b data-color-sum="brightness">${signed(values.brightness)}</b></span>
          <span>C <b data-color-sum="contrast">×${Number(values.contrast).toFixed(2)}</b></span>
          <span>S <b data-color-sum="saturation">×${Number(values.saturation).toFixed(2)}</b></span>
        </span>
      </summary>
      <div class="clip__style-grid">
        <label class="clip__knob">
          <span>${t(tr, 'js_color_brightness', 'Яркость')}
            <b data-color-out="brightness">${signed(values.brightness)}</b></span>
          <input type="range" data-grade="brightness" min="${brightness.min}"
                 max="${brightness.max}" step="0.02" value="${values.brightness}">
        </label>
        <label class="clip__knob">
          <span>${t(tr, 'js_color_contrast', 'Контраст')}
            <b data-color-out="contrast">×${Number(values.contrast).toFixed(2)}</b></span>
          <input type="range" data-grade="contrast" min="${contrast.min}"
                 max="${contrast.max}" step="0.05" value="${values.contrast}">
        </label>
        <label class="clip__knob">
          <span>${t(tr, 'js_color_saturation', 'Насыщенность')}
            <b data-color-out="saturation">×${Number(values.saturation).toFixed(2)}</b></span>
          <input type="range" data-grade="saturation" min="${saturation.min}"
                 max="${saturation.max}" step="0.05" value="${values.saturation}">
        </label>
        <label class="clip__knob">
          <span>${t(tr, 'js_color_gamma', 'Гамма / средние тона')}
            <b data-color-out="gamma">×${Number(values.gamma).toFixed(2)}</b></span>
          <input type="range" data-grade="gamma" min="${gamma.min}"
                 max="${gamma.max}" step="0.05" value="${values.gamma}">
        </label>
        <p class="clip__style-note">
          ${t(tr, 'js_color_note',
            'Предпросмотр мгновенный; точный цвет рассчитывается при записи MP4. Цветокор и заголовок вшиваются одним проходом.')}
        </p>
        <button type="button" class="clip__style-reset clip__color-reset">
          ${t(tr, 'js_color_reset', 'Сбросить цветокор')}
        </button>
      </div>
    </details>`;
}

/* ==========================================================================
   Кадрирование 9:16 (Framing): режимы, ручная рамка, перерендер и версии
   ========================================================================== */

function framingState(domKey, c = null) {
  if (!framingStates.has(domKey)) {
    const defaultMode = (c && (c.vertical_used || c.vertical_template)) || 'auto';
    framingStates.set(domKey, {
      mode: defaultMode,
      manual_crop: { x: 0.3418, y: 0.0, width: 0.3164, height: 1.0 },
      aspect_locked: true,
      versions: (c && c.versions) || [],
      active_version: 'v1',
    });
  }
  return framingStates.get(domKey);
}

function framingControls(domKey, c, tr) {
  const fState = framingState(domKey, c);
  const currentMode = fState.mode || 'auto';
  const wideUrl = mediaUrl(c.url);
  const cleanWideUrl = wideUrl.replace('.mp4', '.clean.mp4');

  const modeLabels = {
    auto: t(tr, 'js_framing_mode_auto', 'Автоматически'),
    smart: t(tr, 'js_framing_mode_smart', 'Кроп 9:16 — автосопровождение'),
    asd: t(tr, 'js_framing_mode_asd', 'По говорящему'),
    blur: t(tr, 'js_framing_mode_blur', 'Полный кадр с размытием'),
    layout: t(tr, 'js_framing_mode_layout', 'Вебка + экран'),
    manual: t(tr, 'js_framing_mode_manual', 'Ручная рамка'),
  };

  const modeBadges = {
    auto: '⚡ auto',
    smart: '🎯 smart',
    asd: '🗣 asd',
    blur: '🖼 blur',
    layout: '🎮 layout',
    manual: '📐 manual',
  };

  const isManual = currentMode === 'manual';
  const crop = fState.manual_crop || { x: 0.3418, y: 0.0, width: 0.3164, height: 1.0 };
  const versions = fState.versions || [];

  return `
    <details class="disclosure clip__style clip__framing" data-clip-id="${esc(domKey)}">
      <summary>
        <span>${t(tr, 'js_framing_title', 'Кадрирование 9:16')}</span>
        <span class="clip__style-state">
          <span class="clip__framing-current-badge" data-framing-badge="1">${esc(modeBadges[currentMode] || currentMode)}</span>
        </span>
      </summary>
      <div class="clip__framing-body">
        <div class="clip__framing-modes" role="radiogroup" aria-label="${t(tr, 'js_framing_title', 'Кадрирование 9:16')}">
          ${Object.entries(modeLabels).map(([mKey, mLabel]) => `
            <button type="button" class="clip__framing-mode-btn${mKey === currentMode ? ' is-active' : ''}"
                    data-mode="${esc(mKey)}" data-clip-id="${esc(domKey)}">
              <span class="clip__framing-mode-name">${esc(mLabel)}</span>
              <span class="clip__framing-mode-code">${esc(mKey)}</span>
            </button>
          `).join('')}
        </div>

        <div class="clip__crop-editor${isManual ? '' : ' hidden'}" data-clip-id="${esc(domKey)}">
          <div class="clip__crop-editor-header">
            <span class="clip__crop-hint">${t(tr, 'js_crop_hint', 'Перемещайте и масштабируйте рамку для выбора области кадрирования:')}</span>
            <div class="clip__crop-tools">
              <button type="button" class="btn btn--xs clip__crop-lock${fState.aspect_locked !== false ? ' is-active' : ''}"
                      data-clip-id="${esc(domKey)}" title="Фиксировать соотношение 9:16">
                ${fState.aspect_locked !== false ? '🔒 9:16' : '🔓 Свободная'}
              </button>
              <button type="button" class="btn btn--xs clip__crop-center" data-clip-id="${esc(domKey)}">
                ${t(tr, 'js_crop_center', 'По центру 9:16')}
              </button>
            </div>
          </div>

          <div class="clip__crop-container" data-clip-id="${esc(domKey)}">
            <video class="clip__crop-source" src="${cleanWideUrl}#t=0.1" preload="metadata" muted playsinline></video>
            <div class="clip__crop-box" style="left:${(crop.x * 100).toFixed(2)}%; top:${(crop.y * 100).toFixed(2)}%; width:${(crop.width * 100).toFixed(2)}%; height:${(crop.height * 100).toFixed(2)}%;">
              <div class="clip__crop-grid"></div>
              <div class="clip__crop-handle clip__crop-handle--nw" data-handle="nw"></div>
              <div class="clip__crop-handle clip__crop-handle--ne" data-handle="ne"></div>
              <div class="clip__crop-handle clip__crop-handle--sw" data-handle="sw"></div>
              <div class="clip__crop-handle clip__crop-handle--se" data-handle="se"></div>
              <div class="clip__crop-handle clip__crop-handle--n" data-handle="n"></div>
              <div class="clip__crop-handle clip__crop-handle--s" data-handle="s"></div>
              <div class="clip__crop-handle clip__crop-handle--w" data-handle="w"></div>
              <div class="clip__crop-handle clip__crop-handle--e" data-handle="e"></div>
              <span class="clip__crop-badge">9:16</span>
            </div>
          </div>

          <div class="clip__crop-scrub-row">
            <span class="clip__crop-scrub-label">Кадр:</span>
            <input type="range" class="clip__crop-scrub" data-clip-id="${esc(domKey)}" min="0" max="100" step="0.1" value="0">
            <span class="clip__crop-time" data-clip-id="${esc(domKey)}">00:00</span>
            <span class="clip__crop-coords" data-clip-id="${esc(domKey)}">X: ${(crop.x * 100).toFixed(0)}% Y: ${(crop.y * 100).toFixed(0)}% W: ${(crop.width * 100).toFixed(0)}% H: ${(crop.height * 100).toFixed(0)}%</span>
          </div>
        </div>

        <div class="clip__framing-actions">
          <button type="button" class="btn btn--primary btn--rerender-framing" data-clip-id="${esc(domKey)}">
            ${t(tr, 'js_framing_rerender_btn', 'Перерендерить клип')}
          </button>
          <div class="clip__framing-status" aria-live="polite"></div>
        </div>

        <div class="clip__versions-container${versions.length > 1 ? '' : ' hidden'}" data-clip-id="${esc(domKey)}">
          <span class="clip__versions-label">${t(tr, 'js_framing_versions', 'Версии:')}</span>
          <div class="clip__versions-pills">
            ${versions.map(v => `
              <button type="button" class="clip__version-pill${v.version_id === (fState.active_version || 'v1') ? ' is-active' : ''}"
                      data-version-id="${esc(v.version_id)}" data-clip-id="${esc(domKey)}">
                ${esc(v.version_id)} (${esc(v.mode || 'auto')})
              </button>
            `).join('')}
          </div>
        </div>
      </div>
    </details>
  `;
}

let activeCropDrag = null;

function handleCropPointerDown(e) {
  const target = e.target;
  const handle = target.closest && target.closest('.clip__crop-handle');
  const box = target.closest && target.closest('.clip__crop-box');
  if (!handle && !box) return;

  const container = (handle || box).closest('.clip__crop-container');
  if (!container) return;

  const domKey = container.dataset.clipId;
  const fState = framingState(domKey);
  const rect = container.getBoundingClientRect();
  if (!rect.width || !rect.height) return;

  e.preventDefault();
  if (target.setPointerCapture) {
    try { target.setPointerCapture(e.pointerId); } catch (_) {}
  }

  const editor = container.closest('.clip__crop-editor');

  activeCropDrag = {
    pointerId: e.pointerId,
    domKey,
    container,
    box: container.querySelector('.clip__crop-box'),
    coordsEl: editor ? editor.querySelector('.clip__crop-coords') : null,
    badgeEl: container.querySelector('.clip__crop-badge'),
    handle: handle ? handle.dataset.handle : null,
    startX: e.clientX,
    startY: e.clientY,
    initCrop: { ...(fState.manual_crop || { x: 0.3418, y: 0.0, width: 0.3164, height: 1.0 }) },
    rectW: rect.width,
    rectH: rect.height,
    locked: fState.aspect_locked !== false
  };
}

function handleCropPointerMove(e) {
  if (!activeCropDrag || e.pointerId !== activeCropDrag.pointerId) return;
  e.preventDefault();

  const dX = (e.clientX - activeCropDrag.startX) / activeCropDrag.rectW;
  const dY = (e.clientY - activeCropDrag.startY) / activeCropDrag.rectH;
  const init = activeCropDrag.initCrop;
  const fState = framingState(activeCropDrag.domKey);

  let newX = init.x;
  let newY = init.y;
  let newW = init.width;
  let newH = init.height;

  // Normalized width/height ratio for 9:16 target on 16:9 container
  const normRatio = (9.0 / 16.0) / (activeCropDrag.rectW / activeCropDrag.rectH);

  if (!activeCropDrag.handle) {
    // Moving the whole crop box
    newX = Math.max(0, Math.min(1.0 - newW, init.x + dX));
    newY = Math.max(0, Math.min(1.0 - newH, init.y + dY));
  } else {
    // Resizing
    const h = activeCropDrag.handle;
    if (h.includes('e')) newW = Math.max(0.05, Math.min(1.0 - init.x, init.width + dX));
    if (h.includes('s')) newH = Math.max(0.05, Math.min(1.0 - init.y, init.height + dY));
    if (h.includes('w')) {
      const candW = Math.max(0.05, Math.min(init.x + init.width, init.width - dX));
      newX = init.x + (init.width - candW);
      newW = candW;
    }
    if (h.includes('n')) {
      const candH = Math.max(0.05, Math.min(init.y + init.height, init.height - dY));
      newY = init.y + (init.height - candH);
      newH = candH;
    }

    if (activeCropDrag.locked) {
      if (h === 'w' || h === 'e') {
        newH = Math.min(1.0 - newY, newW / normRatio);
        newW = newH * normRatio;
      } else {
        newW = Math.min(1.0 - newX, newH * normRatio);
        newH = newW / normRatio;
      }
    }
  }

  // Bounds clamp
  newW = Math.max(0.05, Math.min(1.0, newW));
  newH = Math.max(0.05, Math.min(1.0, newH));
  newX = Math.max(0, Math.min(1.0 - newW, newX));
  newY = Math.max(0, Math.min(1.0 - newH, newY));

  fState.manual_crop = { x: newX, y: newY, width: newW, height: newH };

  activeCropDrag.box.style.left = (newX * 100).toFixed(2) + '%';
  activeCropDrag.box.style.top = (newY * 100).toFixed(2) + '%';
  activeCropDrag.box.style.width = (newW * 100).toFixed(2) + '%';
  activeCropDrag.box.style.height = (newH * 100).toFixed(2) + '%';

  if (activeCropDrag.coordsEl) {
    activeCropDrag.coordsEl.textContent = `X: ${(newX * 100).toFixed(0)}% Y: ${(newY * 100).toFixed(0)}% W: ${(newW * 100).toFixed(0)}% H: ${(newH * 100).toFixed(0)}%`;
  }
  if (activeCropDrag.badgeEl) {
    activeCropDrag.badgeEl.textContent = activeCropDrag.locked ? '9:16' : `${(newW * activeCropDrag.rectW / (newH * activeCropDrag.rectH)).toFixed(2)}`;
  }
}

function handleCropPointerUp(e) {
  if (activeCropDrag && (!e || e.pointerId === activeCropDrag.pointerId)) {
    activeCropDrag = null;
  }
}

function handleFramingInput(e) {
  const scrub = e.target.closest && e.target.closest('.clip__crop-scrub');
  if (!scrub) return;
  const editor = scrub.closest('.clip__crop-editor');
  if (!editor) return;
  const video = editor.querySelector('.clip__crop-source');
  const timeEl = editor.querySelector('.clip__crop-time');
  if (video && video.duration) {
    const time = (parseFloat(scrub.value) / 100) * video.duration;
    video.currentTime = time;
    if (timeEl) {
      const mins = Math.floor(time / 60);
      const secs = Math.floor(time % 60);
      timeEl.textContent = `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
    }
  }
}

function handleFramingClick(e) {
  const target = e.target;

  const modeBtn = target.closest && target.closest('.clip__framing-mode-btn');
  if (modeBtn) {
    const card = modeBtn.closest('.clip');
    const domKey = modeBtn.dataset.clipId;
    const fState = framingState(domKey);
    const newMode = modeBtn.dataset.mode;
    fState.mode = newMode;

    const body = modeBtn.closest('.clip__framing-body');
    if (body) {
      body.querySelectorAll('.clip__framing-mode-btn').forEach(b => {
        b.classList.toggle('is-active', b.dataset.mode === newMode);
      });
      const editor = body.querySelector('.clip__crop-editor');
      if (editor) editor.classList.toggle('hidden', newMode !== 'manual');
    }
    const badge = card && card.querySelector('[data-framing-badge]');
    if (badge) badge.textContent = newMode;
    return;
  }

  const lockBtn = target.closest && target.closest('.clip__crop-lock');
  if (lockBtn) {
    const domKey = lockBtn.dataset.clipId;
    const fState = framingState(domKey);
    fState.aspect_locked = fState.aspect_locked === false ? true : false;
    lockBtn.classList.toggle('is-active', fState.aspect_locked);
    lockBtn.textContent = fState.aspect_locked ? '🔒 9:16' : '🔓 Свободная';
    return;
  }

  const centerBtn = target.closest && target.closest('.clip__crop-center');
  if (centerBtn) {
    const domKey = centerBtn.dataset.clipId;
    const fState = framingState(domKey);
    fState.manual_crop = { x: 0.3418, y: 0.0, width: 0.3164, height: 1.0 };
    const editor = centerBtn.closest('.clip__crop-editor');
    if (editor) {
      const box = editor.querySelector('.clip__crop-box');
      if (box) {
        box.style.left = '34.18%';
        box.style.top = '0%';
        box.style.width = '31.64%';
        box.style.height = '100%';
      }
      const coords = editor.querySelector('.clip__crop-coords');
      if (coords) coords.textContent = 'X: 34% Y: 0% W: 32% H: 100%';
    }
    return;
  }

  const rerenderBtn = target.closest && target.closest('.btn--rerender-framing');
  if (rerenderBtn) {
    const card = rerenderBtn.closest('.clip');
    if (card) rerenderSingleFraming(card, currentTr());
    return;
  }

  const verPill = target.closest && target.closest('.clip__version-pill');
  if (verPill) {
    const card = verPill.closest('.clip');
    if (card) switchCardVersion(card, verPill.dataset.versionId, currentTr());
    return;
  }
}

async function rerenderSingleFraming(card, tr) {
  const input = card.querySelector('.clip__title-input');
  if (!input) return;
  const domKey = input.dataset.clipId;
  const fState = framingState(domKey);
  const btn = card.querySelector('.btn--rerender-framing');
  const statusEl = card.querySelector('.clip__framing-status');

  let clipUrl = input.dataset.url;
  if (!isValidClipUrl(clipUrl)) {
    clipUrl = recoverClipUrl(card);
  }
  if (!isValidClipUrl(clipUrl)) {
    if (statusEl) {
      statusEl.textContent = t(tr, 'js_clip_url_damaged', 'Ссылка на исходный клип утеряна. Пожалуйста, обновите список клипов (перезагрузите страницу).');
      statusEl.className = 'clip__framing-status is-error';
    }
    return;
  }

  const payload = {
    clip_url: decodeURI(clipUrl),
    vertical_url: isValidClipUrl(input.dataset.vurl) ? decodeURI(input.dataset.vurl) : null,
    subtitle_url: isValidClipUrl(input.dataset.sub) ? decodeURI(input.dataset.sub) : null,
    mode: fState.mode || 'auto',
    manual_crop: fState.mode === 'manual' ? fState.manual_crop : null,
    color_grade: pickColorGrade(colorGrades.get(domKey))
  };

  if (btn) {
    btn.disabled = true;
    btn.textContent = t(tr, 'js_framing_rerendering', 'Кадрирую…');
  }
  if (statusEl) {
    statusEl.textContent = t(tr, 'js_framing_processing', 'Рендер кадрирования в ffmpeg…');
    statusEl.className = 'clip__framing-status is-busy';
  }

  try {
    const res = await fetch('/api/clips/rerender-framing', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    let data = await res.json();
    if (!res.ok) {
      const err = new Error(data.detail ? String(data.detail) : `HTTP ${res.status}`);
      err.status = res.status;
      err.errorType = res.status === 400 ? 'refusal' : 'error';
      throw err;
    }
    if (res.status === 202 && data.render_id) {
      data = await waitForRender(data.render_id);
    }

    [card].concat(twinCards(card)).forEach(target => {
      applyFramingResult(target, data, input.value.trim(), tr);
    });

    if (statusEl) {
      statusEl.textContent = `✓ Готово: версия ${data.version_id} (${data.template || data.mode})`;
      statusEl.className = 'clip__framing-status is-success';
    }
  } catch (err) {
    if (statusEl) {
      const isRefusal = err.errorType === 'refusal' || err.status === 400;
      if (isRefusal) {
        statusEl.textContent = `⚠️ ${err.message || String(err)}`;
        statusEl.className = 'clip__framing-status is-refusal';
      } else {
        statusEl.textContent = `Ошибка: ${err.message || String(err)}`;
        statusEl.className = 'clip__framing-status is-error';
      }
    }
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = t(tr, 'js_framing_rerender_btn', 'Перерендерить клип');
    }
  }
}

async function switchCardVersion(card, verId, tr) {
  const input = card.querySelector('.clip__title-input');
  if (!input) return;
  const statusEl = card.querySelector('.clip__framing-status');

  let clipUrl = input.dataset.url;
  if (!isValidClipUrl(clipUrl)) {
    clipUrl = recoverClipUrl(card);
  }
  if (!isValidClipUrl(clipUrl)) {
    if (statusEl) {
      statusEl.textContent = t(tr, 'js_clip_url_damaged', 'Ссылка на исходный клип утеряна. Пожалуйста, обновите список клипов (перезагрузите страницу).');
      statusEl.className = 'clip__framing-status is-error';
    }
    return;
  }

  try {
    const res = await fetch('/api/clips/switch-version', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        clip_url: decodeURI(clipUrl),
        version_id: verId
      })
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail ? String(data.detail) : `HTTP ${res.status}`);

    [card].concat(twinCards(card)).forEach(target => {
      applyFramingResult(target, data, input.value.trim(), tr);
    });

    if (statusEl) {
      statusEl.textContent = `✓ Активна версия ${verId}`;
      statusEl.className = 'clip__framing-status is-success';
    }
  } catch (err) {
    if (statusEl) {
      statusEl.textContent = `Ошибка переключения: ${err.message || String(err)}`;
      statusEl.className = 'clip__framing-status is-error';
    }
  }
}

function applyFramingResult(card, data, title, tr) {
  const input = card.querySelector('.clip__title-input');
  if (!input) return;
  const domKey = input.dataset.clipId;
  const fState = framingState(domKey);

  fState.active_version = data.version_id || data.active_version;
  if (data.versions) fState.versions = data.versions;

  // Если исходная ссылка в карточке была повреждена — восстанавливаем её до применения
  if (!isValidClipUrl(input.dataset.url)) {
    recoverClipUrl(card);
  }

  applyBurnResult(card, data, title, tr);

  const container = card.querySelector('.clip__versions-container');
  const pillsEl = card.querySelector('.clip__versions-pills');
  const activeVer = fState.active_version;
  if (container && pillsEl && data.versions && data.versions.length > 1) {
    container.classList.remove('hidden');
    pillsEl.innerHTML = data.versions.map(v => `
      <button type="button" class="clip__version-pill${v.version_id === activeVer ? ' is-active' : ''}"
              data-version-id="${esc(v.version_id)}" data-clip-id="${esc(domKey)}">
        ${esc(v.version_id)} (${esc(v.mode || 'auto')})
      </button>
    `).join('');
  }

  const badge = card.querySelector('[data-framing-badge]');
  if (badge) {
    badge.textContent = `${activeVer} (${data.template || data.mode || ''})`;
  }
}

/* Кегль превью ведётся от РЕАЛЬНОЙ ширины плеера: в кадре он тоже задан долей
   ширины. Плеер вертикального клипа получает ширину из своей пропорции и уже
   отрисованной высоты, поэтому до загрузки метаданных ширины может не быть —
   тогда кегль не трогаем и работает запасное значение из CSS. */
const frameObservers = new WeakMap();

function frameWidthOf(card) {
  const player = card.querySelector('.clip__player');
  const box = card.querySelector('.clip__preview-box');
  const width = (player && player.getBoundingClientRect().width)
    || (box && box.getBoundingClientRect().width) || 0;
  return width > 1 ? width : null;
}

function watchFrameWidth(card) {
  const box = card.querySelector('.clip__preview-box');
  if (!box || typeof ResizeObserver === 'undefined' || frameObservers.has(box)) return;
  const observer = new ResizeObserver(() => {
    // Только на смену ширины: иначе собственная правка кегля могла бы вызвать
    // следующий вызов наблюдателя по кругу.
    const width = frameWidthOf(card);
    if (!width || box.dataset.frameWidth === String(Math.round(width))) return;
    applyTitlePreview(card);
  });
  observer.observe(box);
  frameObservers.set(box, observer);
}

function applyTitlePreview(card, reveal = false) {
  if (!card) return;
  const domKey = card.querySelector('.clip__title-input');
  const key = domKey && domKey.dataset.clipId;
  const values = key && titleStyles.get(key);
  const overlay = card.querySelector('.clip__title-overlay');
  if (!values || !overlay) return;
  const base = baseSizeFor(titleStyleMeta, (domKey.dataset.style || 'tiktok_classic'));
  const width = frameWidthOf(card);
  const vars = previewVars(values, base, width, 1080, emScaleOf(titleStyleMeta));
  for (const [name, value] of Object.entries(vars)) overlay.style.setProperty(name, value);
  overlay.dataset.position = values.position;
  const box = card.querySelector('.clip__preview-box');
  if (box && width) box.dataset.frameWidth = String(Math.round(width));
  watchFrameWidth(card);
  // Открывать заголовок имеет смысл только когда его правят: наблюдатель за
  // размером не должен возвращать его на экран посреди воспроизведения.
  if (reveal) overlay.classList.remove('is-hidden');
}

function syncKnobLabels(card, values, tr) {
  const out = (name, text) => {
    const el = card.querySelector(`[data-out="${name}"]`);
    if (el) el.textContent = text;
  };
  out('size', `×${Number(values.size).toFixed(2)}`);
  out('outline', String(values.outline));
  out('shadow', String(values.shadow));
  out('duration', `${Number(values.duration).toFixed(1)} ${t(tr, 'js_sec', 'с')}`);
  out('plate_alpha', `${Math.round(values.plate_alpha * 100)}%`);
  out('plate_radius', String(values.plate_radius));
  const swatch = card.querySelector('[data-sum="colour"]');
  if (swatch) swatch.style.background = values.colour;
  const putSummary = (name, text) => {
    const el = card.querySelector(`[data-sum="${name}"]`);
    if (el) el.textContent = text;
  };
  putSummary('position', positionLabel(tr, values.position));
  putSummary('mode', values.mode === 'static'
    ? t(tr, 'js_title_mode_static', 'Постоянный')
    : t(tr, 'js_title_mode_intro', 'В начале'));
  const duration = card.querySelector('[data-knob="duration"]');
  if (duration) duration.disabled = values.mode === 'static';

}

function handleTitleStyleInput(e) {
  const control = e.target.closest('[data-knob]');
  if (!control) return;
  const card = control.closest('.clip');
  const input = card && card.querySelector('.clip__title-input');
  if (!input) return;
  const values = titleStyles.get(input.dataset.clipId);
  if (!values) return;
  // Ручки крутят — значит карточку открыли и настроили. Пересобирать её на
  // очередном пополнении списка нельзя: закроется раскрытый блок настроек.
  card.dataset.touched = '1';
  disarmRerender(card);

  const name = control.dataset.knob;
  if (control.type === 'checkbox') values[name] = control.checked;
  else if (control.type === 'range') values[name] = Number(control.value);
  else values[name] = control.value;

  const tr = currentTr();
  syncKnobLabels(card, values, tr);
  applyTitlePreview(card, true);
  syncTwinStyle(card, values, tr);
  rememberStyle(values);
}

/* Значения -> сами контролы. Раньше этот обход стоял только в сбросе к
   профилю; теперь им же выравнивается вторая карточка того же момента. */
function syncKnobControls(card, values) {
  card.querySelectorAll('[data-knob]').forEach(control => {
    const name = control.dataset.knob;
    if (control.type === 'checkbox') control.checked = Boolean(values[name]);
    else control.value = values[name];
  });
  card.querySelectorAll('.clip__pos button').forEach(b => {
    b.setAttribute('aria-pressed', String(b.dataset.pos === values.position));
  });
  card.querySelectorAll('.clip__mode button').forEach(b => {
    b.setAttribute('aria-pressed', String(b.dataset.mode === values.mode));
  });
  const duration = card.querySelector('[data-knob="duration"]');
  if (duration) duration.disabled = values.mode === 'static';
}

/* Ручки в паре крутятся вместе. Объект значений у карточек общий (его связал
   renderClips), поэтому переписать нужно только видимую часть. */
function syncTwinStyle(card, values, tr) {
  twinCards(card).forEach(twin => {
    twin.dataset.touched = '1';
    // Обычно объект уже общий (его связал renderClips). Если по какой-то
    // причине нет — сводим здесь, иначе контролы показывали бы одно, а в
    // прожиг ушло бы другое.
    const field = twin.querySelector('.clip__title-input');
    if (field && field.dataset.clipId) titleStyles.set(field.dataset.clipId, values);
    syncKnobControls(twin, values);
    syncKnobLabels(twin, values, tr);
    applyTitlePreview(twin, true);
    disarmRerender(twin);
  });
}

function bakedGradeOf(player) {
  return parseColorGrade(player && player.dataset.bakedGrade);
}

function applyColorPreview(card) {
  if (!card) return;
  const input = card.querySelector('.clip__title-input');
  const player = card.querySelector('.clip__player');
  const values = input && colorGrades.get(input.dataset.clipId);
  if (!player || !values) return;
  player.style.filter = previewFilter(values, bakedGradeOf(player));
}

function syncColorLabels(card, values) {
  const put = (selector, text) => {
    const el = card.querySelector(selector);
    if (el) el.textContent = text;
  };
  put('[data-color-out="brightness"]', signed(values.brightness));
  put('[data-color-sum="brightness"]', signed(values.brightness));
  for (const name of ['contrast', 'saturation', 'gamma']) {
    const text = `×${Number(values[name]).toFixed(2)}`;
    put(`[data-color-out="${name}"]`, text);
    put(`[data-color-sum="${name}"]`, text);
  }
}

function syncColorControls(card, values) {
  card.querySelectorAll('[data-grade]').forEach(control => {
    control.value = values[control.dataset.grade];
  });
  syncColorLabels(card, values);
}

function syncTwinColor(card, values) {
  twinCards(card).forEach(twin => {
    twin.dataset.touched = '1';
    const field = twin.querySelector('.clip__title-input');
    if (field && field.dataset.clipId) colorGrades.set(field.dataset.clipId, values);
    syncColorControls(twin, values);
    applyColorPreview(twin);
    disarmRerender(twin);
  });
}

function handleColorGradeInput(e) {
  const control = e.target.closest('[data-grade]');
  if (!control) return;
  const card = control.closest('.clip');
  const input = card && card.querySelector('.clip__title-input');
  const values = input && colorGrades.get(input.dataset.clipId);
  if (!card || !values) return;
  values[control.dataset.grade] = Number(control.value);
  card.dataset.touched = '1';
  disarmRerender(card);
  syncColorLabels(card, values);
  applyColorPreview(card);
  syncTwinColor(card, values);
}

function handleColorGradeClick(e) {
  const reset = e.target.closest('.clip__color-reset');
  if (!reset) return;
  const card = reset.closest('.clip');
  const input = card && card.querySelector('.clip__title-input');
  const values = input && colorGrades.get(input.dataset.clipId);
  const fresh = colorDefaults(titleStyleMeta);
  if (!card || !values || !fresh) return;
  Object.assign(values, fresh);
  card.dataset.touched = '1';
  disarmRerender(card);
  syncColorControls(card, values);
  applyColorPreview(card);
  syncTwinColor(card, values);
}

function handleTitleStyleClick(e) {
  const posBtn = e.target.closest('.clip__pos button');
  const modeBtn = e.target.closest('.clip__mode button');
  const resetBtn = e.target.closest('.clip__title-reset');
  if (!posBtn && !modeBtn && !resetBtn) return;
  const card = (posBtn || modeBtn || resetBtn).closest('.clip');
  const input = card && card.querySelector('.clip__title-input');
  if (!input) return;
  const key = input.dataset.clipId;
  const values = titleStyles.get(key);
  if (!values) return;

  const tr = currentTr();
  card.dataset.touched = '1';
  disarmRerender(card);

  if (posBtn) {
    values.position = posBtn.dataset.pos;
    card.querySelectorAll('.clip__pos button').forEach(b => {
      b.setAttribute('aria-pressed', String(b === posBtn));
    });
    syncKnobLabels(card, values, tr);
  } else if (modeBtn) {
    values.mode = modeBtn.dataset.mode;
    card.querySelectorAll('.clip__mode button').forEach(b => {
      b.setAttribute('aria-pressed', String(b === modeBtn));
    });
    syncKnobLabels(card, values, tr);
  } else {
    // Возврат к профилю: ручки снова показывают то, что даёт сам стиль
    // субтитров, и память забывается — иначе следующий клип снова получил бы
    // старое оформление.
    const fresh = defaultsFor(titleStyleMeta, input.dataset.style || 'tiktok_classic');
    if (!fresh) return;
    Object.assign(values, fresh);
    syncKnobControls(card, values);
    syncKnobLabels(card, values, tr);
  }
  applyTitlePreview(card, true);
  syncTwinStyle(card, values, tr);
  rememberStyle(values);
}

function handleTitleInput(e) {
  const input = e.target.closest('.clip__title-input');
  if (!input) return;
  const card = input.closest('.clip');
  if (!card) return;
  // С этого момента карточка принадлежит человеку: пересобирать её на
  // очередном пополнении списка нельзя — вместе с DOM уедет и правка.
  card.dataset.touched = '1';
  // Подтверждение выдавалось под конкретный текст. Текст изменился — значит
  // подтверждать нужно заново.
  disarmRerender(card);
  const overlayText = card.querySelector('.clip__title-overlay-text');
  const overlay = card.querySelector('.clip__title-overlay');
  const val = input.value.trim();
  if (overlayText) {
    overlayText.textContent = formatTitleForOverlay(val);
  }
  if (overlay) {
    overlay.classList.remove('is-hidden');
  }
  const ctaBtn = card.querySelector('.clip__cta a');
  if (ctaBtn) {
    ctaBtn.download = downloadName(val, ctaBtn.href);
  }
  syncTileTitle(card);

  // Название уходит в файл, а файл у пары один. Оставить во второй карточке
  // прежний текст значит показать неправду и дать вшить не то.
  twinCards(card).forEach(twin => {
    twin.dataset.touched = '1';
    disarmRerender(twin);
    const field = twin.querySelector('.clip__title-input');
    if (field && field.value !== input.value) field.value = input.value;
    const text = twin.querySelector('.clip__title-overlay-text');
    if (text) text.textContent = formatTitleForOverlay(val);
    const layer = twin.querySelector('.clip__title-overlay');
    if (layer) layer.classList.remove('is-hidden');
    const link = twin.querySelector('.clip__cta a');
    if (link) link.download = downloadName(val, link.href);
    syncTileTitle(twin);
  });
}

/* Enter в текстовом поле — рефлекс «применить», и раньше он сразу запускал
   прожиг: перекодирование, которое перезаписывает mp4 на диске без пути назад.
   Вешать необратимое на рефлекс нельзя. Теперь Enter обновляет превью, а
   прожиг просит либо кнопку, либо осознанный Ctrl/Cmd+Enter. */
function handleTitleKeydown(e) {
  if (e.key !== 'Enter' || !e.target || !e.target.matches('.clip__title-input')) return;
  e.preventDefault();
  const card = e.target.closest('.clip');
  if (!card) return;

  if (e.ctrlKey || e.metaKey) {
    const btn = card.querySelector('.btn--rerender');
    if (btn && !btn.disabled) btn.click();
    return;
  }

  applyTitlePreview(card, true);
  const status = card.querySelector('.clip__title-status');
  if (status && !status.classList.contains('is-warn')) {
    status.textContent = t(currentTr(), 'js_title_applied',
                           'Название обновлено в превью. «Вшить в MP4» — записать его в файл.');
    status.className = 'clip__title-status';
  }
}

function handlePlayerTimeUpdate(e) {
  if (!e.target || !e.target.matches || !e.target.matches('.clip__player')) return;
  const box = e.target.closest('.clip__preview-box');
  if (!box) return;
  const overlay = box.querySelector('.clip__title-overlay');
  if (!overlay) return;
  const input = box.closest('.clip') && box.closest('.clip').querySelector('.clip__title-input');
  const values = input && titleStyles.get(input.dataset.clipId);
  const shownFor = values && values.mode === 'static'
    ? Number.POSITIVE_INFINITY
    : (values ? Number(values.duration) : 2.5);
  if (e.target.currentTime > shownFor && !e.target.paused) {
    overlay.classList.add('is-hidden');
  } else {
    overlay.classList.remove('is-hidden');
  }
}

function handlePlayerPause(e) {
  if (!e.target || !e.target.matches || !e.target.matches('.clip__player')) return;
  const box = e.target.closest('.clip__preview-box');
  if (!box) return;
  const overlay = box.querySelector('.clip__title-overlay');
  if (overlay) {
    overlay.classList.remove('is-hidden');
  }
}

/* Прожиг заменяет mp4 на диске (app.py: os.replace поверх исходного файла), и
   вернуть прежний файл из интерфейса нельзя. Поэтому между намерением и
   записью стоит явный шаг: один клик подтверждает, соседняя кнопка отменяет.
   Это единственная точка, где отказ ещё что-то меняет — после старта ffmpeg
   на сервере остановить его нечем. */
function armRerender(btn, card, tr) {
  btn.dataset.armed = '1';
  if (!btn.dataset.idleText) btn.dataset.idleText = btn.textContent.trim();
  btn.textContent = t(tr, 'js_burn_confirm', 'Перезаписать файл');
  btn.classList.add('is-armed');

  if (!card.querySelector('.btn--rerender-cancel')) {
    const cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.className = 'btn btn--rerender-cancel';
    cancel.textContent = t(tr, 'js_burn_cancel', 'Отмена');
    btn.after(cancel);
  }

  const status = card.querySelector('.clip__title-status');
  if (status) {
    status.textContent = t(tr, 'js_burn_warn',
      'Заголовок и цветокор применятся к видео, файл будет заменён. Исходное видео сохранится — его можно вернуть.');
    status.className = 'clip__title-status is-warn';
  }
}

function disarmRerender(card) {
  const btn = card.querySelector('.btn--rerender');
  if (!btn || btn.dataset.armed !== '1') return;
  btn.dataset.armed = '';
  btn.textContent = btn.dataset.idleText || btn.textContent;
  btn.classList.remove('is-armed');
  const cancel = card.querySelector('.btn--rerender-cancel');
  if (cancel) cancel.remove();
  const status = card.querySelector('.clip__title-status');
  if (status && status.classList.contains('is-warn')) {
    status.textContent = '';
    status.className = 'clip__title-status';
  }
}

/* Прожиг длинного клипа идёт десятками секунд. Неподвижное «Вшиваю…» за это
   время читается как зависшая страница, поэтому рядом идут часы.

   Строка статуса — живая область, и тикающие часы читалка объявляла бы раз в
   секунду поверх осмысленного. На время хода часов область замолкает, а
   итог — «вшито» или ошибка — озвучивается уже после их остановки. */
function burnTicker(statusEl, label) {
  if (!statusEl) return () => {};
  const wasLive = statusEl.getAttribute('aria-live') || 'polite';
  statusEl.setAttribute('aria-live', 'off');
  const started = Date.now();
  const paint = () => {
    const s = Math.floor((Date.now() - started) / 1000);
    statusEl.textContent = `${label} ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  };
  paint();
  const id = setInterval(paint, 1000);
  let stopped = false;
  return () => {
    if (stopped) return;
    stopped = true;
    clearInterval(id);
    statusEl.setAttribute('aria-live', wasLive);
  };
}

/* «Ошибка вшивания: HTTP 500» человеку, который правил название, не говорит
   ничего и не подсказывает, что делать. Код ответа переводится в понятную
   причину и понятное следующее действие; исходная строка остаётся в title. */
function burnErrorText(err, tr) {
  const status = err && err.status;
  if (!status) {
    return t(tr, 'js_burn_err_net',
             'не удалось связаться с сервером — проверьте, что он запущен.');
  }
  if (status === 400) {
    // 400 приходит из проверок самого эндпоинта («название пустое», «путь
    // за пределами папки») — это уже осмысленный текст, пересказывать нечего.
    return err.message;
  }
  if (status === 404) {
    return t(tr, 'js_burn_err_gone',
             'файл клипа не найден — похоже, папку прогона уже очистили. Запустите нарезку заново.');
  }
  if (status >= 500) {
    return t(tr, 'js_burn_err_encode',
             'сервер не смог перекодировать видео. Подробности — в журнале сервера.');
  }
  return err.message;
}

/* Разложить итог прожига по одной карточке: ссылки, кадр в плеере, поле.
   Вынесено из обработчика, потому что применять это нужно и ко второй карточке
   того же момента — файл-то один. */
function applyBurnResult(card, data, newTitle, tr) {
  const field = card.querySelector('.clip__title-input');
  if (field) {
    if (isNonEmptyString(data.url)) field.dataset.url = data.url;
    if (isNonEmptyString(data.vertical_url)) field.dataset.vurl = data.vertical_url;
    if (isNonEmptyString(data.subtitle_url)) field.dataset.sub = data.subtitle_url;
    if (newTitle && typeof newTitle === 'string' && field.value.trim() !== newTitle) field.value = newTitle;
    if (!isValidClipUrl(field.dataset.url)) recoverClipUrl(card);
  }
  card.dataset.touched = '1';
  syncTileTitle(card);
  // В деке на двадцать плиток «который я уже обработал» — вопрос, на который
  // иначе отвечает только открытие каждой по очереди. Возврат метку снимает.
  if (data.restored) unmarkTileBurned(card);
  else markTileBurned(card, tr);

  // Кнопка возврата живёт ровно пока у сервера есть точка возврата.
  const restoreBtn = card.querySelector('.clip__restore');
  if (restoreBtn) {
    restoreBtn.classList.toggle('hidden', !data.restorable);
    disarmRestore(card);
  }

  const player = card.querySelector('.clip__player');
  if (player) {
    const curTime = player.currentTime || 0;
    const isPaused = player.paused;
    // Новая версия — новые строки файлов в сервисе. Через 15 минут ссылка
    // протухнет, и обновлять её надо уже на новую версию, а не на прежнюю.
    const files = data.files || {};
    if (files.vertical || files.horizontal) player.dataset.fileId = files.vertical || files.horizontal;
    const activeVideo = (isNonEmptyString(data.vertical_url) && data.vertical_url) ||
                        (isNonEmptyString(data.url) && data.url) ||
                        (field && (field.dataset.vurl || field.dataset.url));
    if (activeVideo) {
      player.src = activeVideo + '#t=' + Math.max(0.1, curTime);
      // Какая коррекция уже впечена в файл: превью показывает только разницу.
      // После возврата исходник мог быть без коррекции вовсе.
      if (data.color_grade) player.dataset.bakedGrade = JSON.stringify(data.color_grade);
      else if (data.restored) delete player.dataset.bakedGrade;
      player.load();
      applyColorPreview(card);
      if (!isPaused) player.play().catch(() => {});
    }
  }

  const ctaBtn = card.querySelector('.clip__cta a');
  if (ctaBtn) {
    const activeCta = (isNonEmptyString(data.vertical_url) && data.vertical_url) ||
                      (isNonEmptyString(data.url) && data.url) ||
                      (field && (field.dataset.vurl || field.dataset.url));
    if (activeCta) {
      ctaBtn.href = activeCta;
      ctaBtn.download = downloadName(newTitle || (field ? field.value.trim() : ''), ctaBtn.href);
    }
  }
  card.querySelectorAll('.clip__files a').forEach(a => {
    if (a.textContent.includes('9:16') && isNonEmptyString(data.vertical_url)) a.href = data.vertical_url;
    else if (a.textContent.includes('16:9') && isNonEmptyString(data.url)) a.href = data.url;
  });

  // Во второй карточке прожиг никто не запускал, и её статус обязан сказать,
  // почему её файл вдруг изменился.
  const status = card.querySelector('.clip__title-status');
  if (status && !card.querySelector('.btn--rerender:disabled')
      && !card.querySelector('.clip__restore:disabled')) {
    status.textContent = data.restored
      ? t(tr, 'js_restored_twin', '✓ Обновлено: во второй карточке вернули исходное видео')
      : t(tr, 'js_burned_twin', '✓ Обновлено: заголовок вшит во второй карточке');
    status.className = 'clip__title-status is-success';
  }
}

/* Копирование описания. Буфер обмена недоступен без https и в части
   встроенных браузеров — тогда текст выделяется, и остаётся нажать Ctrl+C:
   молча не сделать ничего было бы хуже. */
async function handleCopyDescription(e) {
  const btn = e.target.closest && e.target.closest('.clip__desc-copy');
  if (!btn) return;
  const tr = currentTr();
  const text = btn.dataset.text || '';
  const idle = btn.dataset.idleText || btn.textContent.trim();
  btn.dataset.idleText = idle;
  let copied = false;
  try {
    await navigator.clipboard.writeText(text);
    copied = true;
  } catch {
    const out = btn.parentElement && btn.parentElement.querySelector('.clip__desc-text');
    if (out) {
      const range = document.createRange();
      range.selectNodeContents(out);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
    }
  }
  btn.textContent = copied
    ? t(tr, 'js_desc_copied', '✓ Скопировано')
    : t(tr, 'js_desc_select', 'Выделено — нажмите Ctrl+C');
  clearTimeout(btn._reset);
  btn._reset = setTimeout(() => { btn.textContent = idle; }, 1800);
}

/* Возврат к виду до первого прожига.

   Заменяет файл так же, как прожиг, поэтому и подтверждается так же: первый
   клик говорит, что произойдёт, второй делает. */
function disarmRestore(card) {
  const btn = card.querySelector('.clip__restore');
  if (!btn || btn.dataset.armed !== '1') return;
  btn.dataset.armed = '';
  btn.textContent = btn.dataset.idleText || btn.textContent;
  btn.classList.remove('is-armed');
}

async function handleRestoreTitle(e) {
  const btn = e.target.closest('.clip__restore');
  if (!btn) return;
  const card = btn.closest('.clip');
  const input = card && card.querySelector('.clip__title-input');
  if (!input) return;
  const tr = currentTr();

  if (btn.dataset.armed !== '1') {
    btn.dataset.armed = '1';
    if (!btn.dataset.idleText) btn.dataset.idleText = btn.textContent.trim();
    btn.textContent = t(tr, 'js_restore_confirm',
      'Вернуть? Вшитый заголовок пропадёт, название станет прежним');
    btn.classList.add('is-armed');
    return;
  }

  const statusEl = card.querySelector('.clip__title-status');

  let clipUrl = input.dataset.url;
  if (!isValidClipUrl(clipUrl)) {
    clipUrl = recoverClipUrl(card);
  }
  if (!isValidClipUrl(clipUrl)) {
    if (statusEl) {
      statusEl.textContent = t(tr, 'js_clip_url_damaged', 'Ссылка на исходный клип утеряна. Пожалуйста, обновите список клипов (перезагрузите страницу).');
      statusEl.className = 'clip__title-status is-error';
    }
    btn.disabled = false;
    btn.dataset.armed = '';
    btn.classList.remove('is-armed');
    btn.textContent = btn.dataset.idleText || t(tr, 'js_restore_btn', 'Вернуть исходное видео');
    return;
  }

  btn.disabled = true;
  btn.textContent = t(tr, 'js_restoring', 'Возвращаю…');
  try {
    const res = await fetch('/api/clips/restore-title', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        clip_url: decodeURI(clipUrl),
        vertical_url: isValidClipUrl(input.dataset.vurl) ? decodeURI(input.dataset.vurl) : null,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw Object.assign(new Error(data.detail ? String(data.detail) : `HTTP ${res.status}`),
                          { status: res.status });
    }
    [card].concat(twinCards(card)).forEach(target => applyBurnResult(target, data, data.title || '', tr));
    if (statusEl) {
      statusEl.textContent = t(tr, 'js_restored_ok', '✓ Возвращено исходное видео');
      statusEl.className = 'clip__title-status is-success';
    }
  } catch (err) {
    if (statusEl) {
      // 409 — точки возврата нет: это уже осмысленный текст сервера.
      statusEl.textContent = `${t(tr, 'js_restore_err', 'Не удалось вернуть')}: ` +
        (err.status === 409 ? err.message : burnErrorText(err, tr));
      statusEl.className = 'clip__title-status is-error';
      statusEl.title = err.message || String(err);
    }
    if (err.status === 409) btn.classList.add('hidden');
  } finally {
    btn.disabled = false;
    btn.dataset.armed = '';
    btn.classList.remove('is-armed');
    btn.textContent = btn.dataset.idleText || t(tr, 'js_restore_btn', 'Вернуть исходное видео');
  }
}

/* Дождаться перерисовки, поставленной в очередь (этап 4).

   Опрос раз в секунду: прожиг идёт секунды, и чаще спрашивать незачем. Сеть
   может моргнуть на одном опросе — это не повод объявлять прожиг проваленным,
   поэтому несколько сбоев подряд прощаются. Ошибка клипа приходит строкой
   итога с кодом, и burnErrorText переводит её так же, как прямой ответ. */
async function waitForRender(renderId) {
  const failure = (message, status, errorType) => Object.assign(new Error(message), { status, errorType });
  let misses = 0;
  for (;;) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    let res;
    try {
      res = await fetch('/api/renders/' + encodeURIComponent(renderId));
    } catch (err) {
      if (++misses >= 5) throw err;
      continue;
    }
    misses = 0;
    const state = await res.json().catch(() => ({}));
    if (!res.ok) throw failure(state.detail ? String(state.detail) : `HTTP ${res.status}`, res.status, state.error_type);
    if (state.status === 'done') {
      const item = (state.results || [])[0];
      if (!item) throw failure('render_empty', 500);
      if (!item.ok) {
        const errType = item.error_type || state.error_type || (item.status === 400 ? 'refusal' : 'error');
        throw failure(item.refusal || item.error || 'render_failed', item.status || state.http_status || 500, errType);
      }
      return item;
    }
    if (state.status === 'error') throw failure(state.error || 'render_failed', 500, 'error');
  }
}

async function burnSingleCard(card, tr) {
  const input = card.querySelector('.clip__title-input');
  if (!input) return { ok: false, error: new Error('no_input') };
  const btn = card.querySelector('.btn--rerender');
  const statusEl = card.querySelector('.clip__title-status');
  const newTitle = input.value.trim();

  if (!newTitle) {
    if (statusEl) {
      statusEl.textContent = t(tr, 'js_burn_err_empty', 'Название не может быть пустым');
      statusEl.className = 'clip__title-status is-error';
    }
    return { ok: false, error: new Error('empty_title') };
  }

  let clipUrl = input.dataset.url;
  if (!isValidClipUrl(clipUrl)) {
    clipUrl = recoverClipUrl(card);
  }
  if (!isValidClipUrl(clipUrl)) {
    if (statusEl) {
      statusEl.textContent = t(tr, 'js_clip_url_damaged', 'Ссылка на исходный клип утеряна. Пожалуйста, обновите список клипов (перезагрузите страницу).');
      statusEl.className = 'clip__title-status is-error';
    }
    return { ok: false, error: new Error('invalid_clip_url') };
  }

  const payload = {
    clip_url: decodeURI(clipUrl),
    vertical_url: isValidClipUrl(input.dataset.vurl) ? decodeURI(input.dataset.vurl) : null,
    subtitle_url: isValidClipUrl(input.dataset.sub) ? decodeURI(input.dataset.sub) : null,
    new_title: newTitle,
    subtitle_style: input.dataset.style || 'tiktok_classic',
    title_style: pickStyle(titleStyles.get(input.dataset.clipId)),
    color_grade: pickColorGrade(colorGrades.get(input.dataset.clipId))
  };

  card.dataset.touched = '1';
  const idleText = btn ? (btn.dataset.idleText || btn.textContent) : 'Вшить в MP4';
  if (btn) {
    const cancel = card.querySelector('.btn--rerender-cancel');
    if (cancel) cancel.remove();
    btn.disabled = true;
    btn.classList.remove('is-armed');
    btn.textContent = t(tr, 'js_burning', 'Вшиваю…');
  }
  input.disabled = true;
  const stopTicker = burnTicker(statusEl, t(tr, 'js_burning', 'Вшиваю…'));
  if (statusEl) statusEl.className = 'clip__title-status';

  try {
    const res = await fetch('/api/clips/rerender-title', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    let data = await res.json();
    if (!res.ok) {
      const failure = new Error(data.detail ? String(data.detail) : `HTTP ${res.status}`);
      failure.status = res.status;
      throw failure;
    }
    // Сервис прожигает в очереди и сразу отвечает 202 с номером задачи;
    // локальный инструмент — на месте и отвечает итогом.
    if (res.status === 202 && data.render_id) data = await waitForRender(data.render_id);

    [card].concat(twinCards(card)).forEach(target => applyBurnResult(target, data, newTitle, tr));
    stopTicker();
    if (statusEl) {
      statusEl.textContent = t(tr, 'js_burned_ok', '✓ Вшито в видео');
      statusEl.className = 'clip__title-status is-success';
    }
    return { ok: true, data };
  } catch (err) {
    stopTicker();
    if (statusEl) {
      statusEl.textContent = `${t(tr, 'js_burn_err', 'Ошибка вшивания')}: ${burnErrorText(err, tr)}`;
      statusEl.className = 'clip__title-status is-error';
      statusEl.title = err.message || String(err);
    }
    return { ok: false, error: err };
  } finally {
    stopTicker();
    if (btn) {
      btn.disabled = false;
      btn.dataset.armed = '';
      btn.textContent = idleText;
    }
    input.disabled = false;
  }
}

async function handleRerenderTitle(e) {
  const cancelBtn = e.target.closest('.btn--rerender-cancel');
  if (cancelBtn) {
    const card = cancelBtn.closest('.clip');
    if (card) disarmRerender(card);
    return;
  }

  const btn = e.target.closest('.btn--rerender');
  if (!btn) return;
  const card = btn.closest('.clip');
  if (!card) return;
  const input = card.querySelector('.clip__title-input');
  if (!input) return;
  const statusEl = card.querySelector('.clip__title-status');
  const newTitle = input.value.trim();

  const tr = currentTr();

  if (!newTitle) {
    if (statusEl) {
      statusEl.textContent = t(tr, 'js_burn_err_empty', 'Название не может быть пустым');
      statusEl.className = 'clip__title-status is-error';
    }
    return;
  }

  // Первый клик только объявляет, что произойдёт. Записывает второй.
  if (btn.dataset.armed !== '1') {
    armRerender(btn, card, tr);
    return;
  }

  await burnSingleCard(card, tr);
}

let isBatchBurning = false;

function disarmBurnAll(allBtns, restoreText = true) {
  allBtns.forEach(b => {
    b.dataset.armed = '';
    b.classList.remove('is-armed');
    if (restoreText && b.dataset.idleText) {
      b.textContent = b.dataset.idleText;
    }
    const cancel = b.parentElement && b.parentElement.querySelector('.btn--burn-all-cancel');
    if (cancel) cancel.remove();
  });
}

async function handleBurnAllTitles(e) {
  const cancelBtn = e.target.closest('.btn--burn-all-cancel');
  if (cancelBtn) {
    const allBtns = document.querySelectorAll('.btn--burn-all');
    disarmBurnAll(allBtns, true);
    return;
  }

  const btn = e.target.closest('.btn--burn-all');
  if (!btn) return;
  if (isBatchBurning) return;

  const tr = currentTr();
  const allBtns = Array.from(document.querySelectorAll('.btn--burn-all'));

  // Первый клик взводит подтверждение
  if (btn.dataset.armed !== '1') {
    allBtns.forEach(b => {
      b.dataset.armed = '1';
      if (!b.dataset.idleText) b.dataset.idleText = b.textContent.trim();
      b.textContent = t(tr, 'js_burn_all_confirm', 'Точно вшить во все видео?');
      b.classList.add('is-armed');
    });

    if (!btn.parentElement.querySelector('.btn--burn-all-cancel')) {
      const cancel = document.createElement('button');
      cancel.type = 'button';
      cancel.className = 'btn btn--burn-all-cancel';
      cancel.textContent = t(tr, 'js_burn_cancel', 'Отмена');
      btn.after(cancel);
    }
    return;
  }

  // Второй клик запускает пакетный прожиг
  disarmBurnAll(allBtns, false);

  const allCards = Array.from(document.querySelectorAll('#clipsList .clip'));
  const uniqueCards = [];
  const seenUrls = new Set();
  for (const card of allCards) {
    const input = card.querySelector('.clip__title-input');
    if (!input) continue;
    const url = input.dataset.url || '';
    if (!url || seenUrls.has(url)) continue;
    seenUrls.add(url);
    uniqueCards.push(card);
  }

  if (!uniqueCards.length) {
    allBtns.forEach(b => {
      b.textContent = t(tr, 'js_burn_all_none', 'Нет клипов для вшивания');
      setTimeout(() => {
        b.textContent = b.dataset.idleText || t(tr, 'js_burn_all_btn', 'Вшить все названия');
      }, 3000);
    });
    return;
  }

  isBatchBurning = true;
  allBtns.forEach(b => {
    b.disabled = true;
    b.classList.add('is-burning');
    b.textContent = t(tr, 'js_burn_all_progress', 'Вшиваю ({done}/{total})…')
      .replace('{done}', '0').replace('{total}', String(uniqueCards.length));
  });

  let doneCount = 0;
  let failedCount = 0;

  for (let i = 0; i < uniqueCards.length; i++) {
    const card = uniqueCards[i];
    allBtns.forEach(b => {
      b.textContent = t(tr, 'js_burn_all_progress', 'Вшиваю ({done}/{total})…')
        .replace('{done}', String(i + 1)).replace('{total}', String(uniqueCards.length));
    });

    const res = await burnSingleCard(card, tr);
    if (res.ok) {
      doneCount++;
    } else {
      failedCount++;
    }
  }

  isBatchBurning = false;
  allBtns.forEach(b => {
    b.disabled = false;
    b.classList.remove('is-burning');
    if (failedCount === 0) {
      b.classList.add('is-success');
      b.textContent = t(tr, 'js_burn_all_done', '✓ Все названия вшиты') + ` (${doneCount})`;
    } else {
      b.textContent = t(tr, 'js_burn_all_partial', 'Вшито {done} из {total}')
        .replace('{done}', String(doneCount)).replace('{total}', String(uniqueCards.length)) +
        ` (${failedCount} с ошибкой)`;
    }
    setTimeout(() => {
      b.classList.remove('is-success');
      b.textContent = b.dataset.idleText || t(tr, 'js_burn_all_btn', 'Вшить все названия');
    }, 4500);
  });
}

// initLegacy запускается при каждом заходе на главную, а document живёт
// дольше: без снятия старых обработчиков «детали» переключались бы дважды
// (то есть не открывались), а оценка уходила бы на сервер повторно.
if (clipClickHandlers) clipClickHandlers.forEach(h => document.removeEventListener('click', h));
clipClickHandlers = [handleRerenderTitle, handleRestoreTitle, handleCopyDescription,
                     handleBurnAllTitles, handleTitleStyleClick,
                     handleColorGradeClick, handleMomentClick,
                     handleRevealTab, handleTileClick, handleStageClick,
                     handleFramingClick];
clipClickHandlers.forEach(h => document.addEventListener('click', h));

// Окно результатов. Уборка после закрытия висит на самом окне, а не на
// document: Esc закрывает <dialog> мимо наших обработчиков, и событие close —
// единственная точка, куда приходят оба пути закрытия.
if (stageCloseHandler) $('clipStage').removeEventListener('close', stageCloseHandler);
stageCloseHandler = releaseStage;
$('clipStage').addEventListener('close', stageCloseHandler);

// Наведение и фокус читают строку подробностей полосы пиков. Делегирование на
// document — маркеры пересобираются на каждое обновление моментов.
if (railHoverHandlers) {
  document.removeEventListener('pointerover', railHoverHandlers[0]);
  document.removeEventListener('focusin', railHoverHandlers[1]);
  document.removeEventListener('pointerleave', railHoverHandlers[2], true);
  document.removeEventListener('focusout', railHoverHandlers[3], true);
  document.removeEventListener('pointermove', railHoverHandlers[4]);
}
railHoverHandlers = [handleMomentPointer, handleMomentPointer,
                     handleMomentLeave, handleMomentLeave, handleChartMove];
document.addEventListener('pointerover', railHoverHandlers[0]);
document.addEventListener('focusin', railHoverHandlers[1]);
document.addEventListener('pointerleave', railHoverHandlers[2], true);
document.addEventListener('focusout', railHoverHandlers[3], true);
document.addEventListener('pointermove', railHoverHandlers[4]);

if (cropPointerHandlers) {
  document.removeEventListener('pointerdown', cropPointerHandlers[0]);
  document.removeEventListener('pointermove', cropPointerHandlers[1]);
  document.removeEventListener('pointerup', cropPointerHandlers[2]);
  document.removeEventListener('pointercancel', cropPointerHandlers[2]);
}
cropPointerHandlers = [handleCropPointerDown, handleCropPointerMove, handleCropPointerUp];
document.addEventListener('pointerdown', cropPointerHandlers[0]);
document.addEventListener('pointermove', cropPointerHandlers[1]);
document.addEventListener('pointerup', cropPointerHandlers[2]);
document.addEventListener('pointercancel', cropPointerHandlers[2]);

if (clipInputHandlers) clipInputHandlers.forEach(h => document.removeEventListener('input', h));
clipInputHandlers = [handleTitleInput, handleTitleStyleInput, handleColorGradeInput, handleFramingInput];
clipInputHandlers.forEach(h => document.addEventListener('input', h));

if (clipChangeHandlers) clipChangeHandlers.forEach(h => document.removeEventListener('change', h));
clipChangeHandlers = [saveClipRating];
clipChangeHandlers.forEach(h => document.addEventListener('change', h));

if (clipKeydownHandlers) clipKeydownHandlers.forEach(h => document.removeEventListener('keydown', h));
clipKeydownHandlers = [handleTitleKeydown, handleStageKeydown];
clipKeydownHandlers.forEach(h => document.addEventListener('keydown', h));

if (clipTimeupdateHandler) document.removeEventListener('timeupdate', clipTimeupdateHandler, true);
clipTimeupdateHandler = handlePlayerTimeUpdate;
document.addEventListener('timeupdate', clipTimeupdateHandler, true);

if (clipPauseHandler) document.removeEventListener('pause', clipPauseHandler, true);
clipPauseHandler = handlePlayerPause;
document.addEventListener('pause', clipPauseHandler, true);
function renderPlot(url) {
  if (!url) return;
  show('plot-section');
  $('plotImg').src = encodeURI(url);
}

/* Опрос обязан пережить смерть сервера. Раньше упавший fetch оставлял
   необработанный промис, интервал продолжал тикать, а статус так и стоял на
   последнем проценте — со стороны неотличимо от идущей работы. */
function failStatus(title, detail) {
  show('status-section');
  $('status-section').classList.add('is-failed');
  $('stageText').textContent = title;
  $('stagePct').textContent = '—';
  if (detail) {
    $('stageDetail').textContent = detail;
    $('stageDetail').classList.remove('hidden');
  } else {
    $('stageDetail').classList.add('hidden');
  }
  if (poller) { clearInterval(poller); poller = null; }
  stopJobClock();
  $('startBtn').disabled = false;
}

function clearStatusFailure() {
  $('status-section').classList.remove('is-failed');
  $('stageDetail').classList.add('hidden');
  pollFails = 0;
}

async function cancelCurrentJob() {
  const btn = $('cancelBtn');
  if (btn) {
    btn.disabled = true;
    btn.textContent = tk('status_cancelling', 'Останавливаю...');
  }
  try {
    // Отмена адресная: раньше запрос гасил единственную задачу сервера, и
    // любой вошедший человек мог оборвать чужой прогон.
    await fetch('/api/jobs/' + encodeURIComponent(CURRENT_JOB) + '/cancel', { method: 'POST' });
  } catch (e) {
    console.error('Cancel request failed', e);
  }
}

async function pollJob(jobId) {
  let data;
  try {
    const res = await fetch(`/api/jobs/${jobId}?log_from=${LOG_AT}`);
    if (res.status === 404) {
      // Сервер жив, но этой задачи не помнит: его перезапустили посреди работы.
      if ($('cancelBtn')) $('cancelBtn').style.display = 'none';
      failStatus(tk('err_title'), tk('err_restarted'));
      return;
    }
    if (!res.ok) throw new Error('HTTP ' + res.status);
    data = await res.json();
    pollFails = 0;
  } catch (e) {
    // Одиночный сбой сети не повод пугать: ждём трёх подряд.
    pollFails++;
    if (pollFails >= 3) {
      if ($('cancelBtn')) $('cancelBtn').style.display = 'none';
      failStatus(tk('err_title'), tk('err_offline'));
    }
    return;
  }

  const p = data.progress || {};
  if (data.run_id) CURRENT_RUN_ID = data.run_id;

  const lang = localStorage.getItem('ui_lang') || 'ru';
  // Fallback chain: ru -> en -> selected
  const tr = Object.assign({}, translations['ru'], translations['en'], translations[lang] || {});

  // Map progress.stage (from Python) to translation keys in i18n.js
  const stageMap = {
    'idle': 'status_running',
    'resolving': 'step_info',
    'scanning': 'step_scan',
    'scoring': 'step_score',
    'refining': 'step_refine',
    'moments': 'panel_moments',
    'cutting': 'step_cut',
    'done': 'step_done',
    'error': 'err_title',
    'cancelled': 'status_cancelled'
  };
  let translatedStage = tr[stageMap[p.stage]] || p.label || '—';
  
  // Try to translate the step label inside cutting
  if (p.cutting) {
    if (p.cutting.label && p.cutting.label.startsWith("Клип ")) {
      p.cutting.label = (tr["js_clip"] || "Clip") + " " + p.cutting.label.substring(5);
    }
    if (p.cutting.step) {
      const stepMap = {
        "Скачиваю отрезок": "step_dl",
        "Кодирую видео": "step_encode",
        "Генерирую название": "step_title",
        "Распознаю речь": "step_asr",
        "Готово": "step_done"
      };
      if (stepMap[p.cutting.step] && tr[stepMap[p.cutting.step]]) {
        p.cutting.step = tr[stepMap[p.cutting.step]];
      }
    }
  }

  $('stageText').textContent = translatedStage;
  $('stagePct').textContent = (p.percent || 0) + '%';
  $('barFill').style.width = (p.percent || 0) + '%';
  renderSteps(p.stage);
  renderStats(p);
  // Длина записи — шкала полосы пиков. Приходит она отдельным полем и обычно
  // раньше самих моментов, поэтому просто держим её актуальной.
  if (p.vod && p.vod.duration) setVodDuration(p.vod.duration);
  setSignal(p.signal);
  renderMoments(p.moments);

  if (Array.isArray(data.log_lines) && data.log_lines.length) {
    LOG_LINES = LOG_LINES.concat(data.log_lines);
  }
  if (typeof data.log_total === 'number') LOG_AT = data.log_total;
  $('log').textContent = LOG_LINES.join('\n');
  $('log').scrollTop = $('log').scrollHeight;

  if (data.status === 'cancelled') {
    clearInterval(poller);
    stopJobClock();
    // Отмена списала прочитанную часть записи — остаток под кнопкой другой.
    refreshQuota();
    $('startBtn').disabled = false;
    if ($('cancelBtn')) $('cancelBtn').style.display = 'none';
    failStatus(tk('status_cancelled', 'Отменено'), tk('msg_cancelled', 'Задача отменена'));
    return;
  }

  // Клипы показываются по мере готовности, а не после всей нарезки: сервер
  // публикует каждый сразу, как он дописан на диск (см. on_clip в app.py).
  // Перерисовка всего списка дешева — их единицы.
  if (data.clips && data.clips.length && data.status === 'running') {
    if (data.clips.length !== RENDERED_CLIPS) {
      RENDERED_CLIPS = data.clips.length;
      renderClips(data.clips, true);
    }
  }

  if (data.status === 'done' || data.status === 'error') {
    clearInterval(poller);
    stopJobClock();
    // Готово — минуты списаны; ошибка — вернулись. Остаток пересчитан сервером.
    refreshQuota();
    $('startBtn').disabled = false;
    if ($('cancelBtn')) $('cancelBtn').style.display = 'none';

    if (data.status === 'error') {
      failStatus(tk('err_title'), tk('err_failed') + (data.error || tk('err_unknown')));
      return;
    }
    renderPlot(data.plot_url);

    if (!data.clips.length) {
      show('clips-section');
      $('clipsVerdict').innerHTML = '';
      $('clipsList').innerHTML = '<p class="muted">' + tk('msg_no_moments') + '</p>';
      return;
    }
    renderClips(data.clips);

    // Пайплайн не падает, если распознавание ничего не дало — клипы просто
    // выходят без текста. Раньше это было видно только в журнале.
    if (LAST_BURN && data.clips.every(c => !c.subtitle_lines)) {
      showBanner(tk('msg_no_subs'));
    }
  }
}

// Переключение интерфейса Платформы
document.querySelectorAll('input[name="platform"]').forEach(radio => {
  radio.addEventListener('change', function() {
    // Первый выбор платформы открывает всю остальную форму — до этого она
    // намеренно спрятана (см. #studio.no-platform), потому что половина
    // контролов имеет смысл только для одной из двух платформ.
    $('studio').classList.remove('no-platform');
    $('runActions').classList.remove('hidden');

    const isYoutube = this.value === 'youtube';
    const modeContainer = $('modeContainer');
    const lblUrl = document.querySelector('label[for="url"]');
    const inputUrl = $('url');
    const hintUrl = document.querySelector('.urlbox .hint');
    const urlCue = $('urlCue') || document.querySelector('.urlbox__cue span');
    
    $('whereCard').classList.toggle('hidden', isYoutube);
    $('methodCard').classList.toggle('hidden', isYoutube);
    $('whatCard').classList.toggle('is-full', isYoutube);

    // «Точность нарезки» (второй, уточняющий проход анализа чата) на YouTube
    // ни на что не влияет — там нет чата, который можно пересканировать
    // (get_heatmap_moments/get_sequential_moments параметр refine не берут
    // вовсе, см. src/pipeline.py). Держать карточку на экране означало бы
    // дать выбор, который никак не отражается на результате.
    if (isYoutube) {
      $('qualityGroup').classList.add('hidden');
    } else if (radioValue('resolution')) {
      // Платформу переключили туда-обратно, а качество видео уже выбрано —
      // возвращаем группу, а не заставляем нажимать по новой.
      $('qualityGroup').classList.remove('hidden');
    }
    $('startBtn').setAttribute('data-i18n', isYoutube ? 'btn_start_youtube' : 'btn_start');
    $('optRawHint').setAttribute('data-i18n', isYoutube ? 'opt_raw_h_youtube' : 'opt_raw_h');
    $('stepScan').setAttribute('data-i18n', isYoutube ? 'step_scan_youtube' : 'step_scan');
    updateResHint();
    syncMethod();   // на YouTube реранкер всегда off — пул и лор считаем заново

    if (isYoutube) {
      modeContainer.style.display = 'block';
      lblUrl.setAttribute('data-i18n', 'lbl_url_youtube');
      inputUrl.placeholder = "https://www.youtube.com/watch?v=...";
      hintUrl.setAttribute('data-i18n', 'hint_url_youtube');
      if (urlCue) {
        urlCue.setAttribute('data-i18n', 'plc_url_youtube');
        urlCue.textContent = "https://www.youtube.com/watch?v=...";
      }
      maybeFetchYoutubeInfo();
    } else {
      modeContainer.style.display = 'none';
      lblUrl.setAttribute('data-i18n', 'lbl_url');
      inputUrl.placeholder = "https://www.twitch.tv/videos/...";
      hintUrl.setAttribute('data-i18n', 'hint_url');
      if (urlCue) {
        urlCue.setAttribute('data-i18n', 'plc_url');
        urlCue.textContent = "https://www.twitch.tv/videos/...";
      }
      seqPausePlayer();
    }

    // Первый экран рассказывает про тот же источник, что выбран в форме:
    // рубильник, hero-график и демо нарезки читают body[data-src].
    setPageSource(isYoutube ? 'youtube' : 'twitch', false);

    const curLang = localStorage.getItem('ui_lang') || 'ru';
    if (typeof setLanguage === 'function') {
      setLanguage(curLang);
    }
  });
});

/* ================= РУБИЛЬНИК ИСТОЧНИКА =================
   Один переключатель на всю страницу. Он не «фильтрует контент», а
   выбирает, про какой сигнал сейчас идёт речь: на Twitch момент даёт
   всплеск чата, на YouTube — пик перемоток. Меняются подписи, форма
   дорожки на сцене и чип-доказательство под ней.

   syncForm=true только для клика по рубильнику: тогда форма запуска
   ниже уже открыта на нужной платформе и шаг не приходится повторять.
   Обратный вызов из формы приходит с syncForm=false, иначе события
   ходили бы по кругу. */
function setPageSource(src, syncForm) {
  const same = document.body.dataset.src === src;
  if (same && !syncForm) return;
  document.body.dataset.src = src;

  document.querySelectorAll('.lever__key').forEach(k => {
    k.setAttribute('aria-pressed', String(k.dataset.src === src));
  });

  // Сигнал у источников разный по форме: у чата это рваные всплески,
  // у перемоток — плавная кривая удержания. Перерисовываем дорожку и
  // прогоняем сцену с начала, чтобы переключение было видно на деле.
  if (!same && typeof window.heroStageReset === 'function') window.heroStageReset();
  window.dispatchEvent(new CustomEvent('peakclip:platform', { detail: { platform: src } }));

  if (syncForm) {
    const radio = document.querySelector('input[name="platform"][value="' + src + '"]');
    if (radio && !radio.checked) {
      radio.checked = true;
      radio.dispatchEvent(new Event('change', { bubbles: true }));
    }
  }
}

document.querySelectorAll('.lever__key').forEach(key => {
  key.addEventListener('click', () => setPageSource(key.dataset.src, true));
});

/* ================= СТЕНА КАНДИДАТОВ =================
   Фон справа от вводного текста. Смысл ровно один: записи много,
   и почти всё в ней — обычные кадры. Раз в несколько секунд один
   загорается цветом источника и получает бирку — это и есть работа
   инструмента, показанная без единой цифры.

   Ширина колонки задана в CSS через auto-fill, поэтому их число
   заранее неизвестно: считаем по факту после раскладки и строим
   столько дорожек, сколько влезло. Каждая дорожка продублирована,
   чтобы бесконечный сдвиг на -50% смыкался без шва.

   Стена молчит при prefers-reduced-motion и пока она за экраном:
   гонять таймер ради невидимой декорации незачем. */
// initHeroDeco and initHeroStage have been replaced by native React components: HeroDeco and HeroStage

  // Остаток и потолки тарифа в форме (этап 5). Без аккаунта — ничего не
  // меняет: /api/account/quota отвечает отказом, и форма остаётся прежней.
  initQuotaForm();

  if (typeof window !== 'undefined') {
    window.startJob = startJob;
    window.cancelCurrentJob = cancelCurrentJob;
    window.setPageSource = setPageSource;
    window.applyPreset = applyPreset;
    window.renderStudio = renderStudio;
    window.applyBurnResult = applyBurnResult;
    window.applyFramingResult = applyFramingResult;
    window.recoverClipUrl = recoverClipUrl;
    window.isValidClipUrl = isValidClipUrl;
    window.isNonEmptyString = isNonEmptyString;
    window.CLIP_STORE = CLIP_STORE;
    window.storeClipData = storeClipData;
    window.rerenderSingleFraming = rerenderSingleFraming;
    window.switchCardVersion = switchCardVersion;
    window.burnSingleCard = burnSingleCard;
  }
}

/* Протухшая ссылка у открытой вкладки.

   Подписанная ссылка живёт 15 минут, а страницу держат открытой часами.
   Играющее видео доигрывает, но перемотка или повтор делают новый запрос — и
   хранилище отвечает отказом. Плеер в этот момент получает событие error;
   тогда просим у сервера свежую ссылку на этот же файл и продолжаем с того же
   места. Один раз: если и новая не открылась, дело не в сроке. */
function refreshExpiredMedia(event) {
  const player = event.target;
  if (!(player instanceof HTMLVideoElement)) return;
  const fileId = player.dataset.fileId;
  if (!fileId || player.dataset.refreshed === '1') return;
  player.dataset.refreshed = '1';
  const at = player.currentTime || 0;
  fetch('/api/clips/' + encodeURIComponent(fileId) + '/url')
    .then((response) => (response.ok ? response.json() : null))
    .then((data) => {
      if (!data || !data.url) return;
      player.src = data.url + '#t=' + Math.max(0.1, at);
      // Следующая протухшая ссылка — через 15 минут, и её тоже надо суметь
      // обновить: отметка снимается, как только новая загрузилась.
      player.addEventListener('loadeddata', () => { delete player.dataset.refreshed; },
                              { once: true });
    })
    .catch(() => {});
}
// Ошибки медиа не всплывают, поэтому слушаем на погружении.
document.addEventListener('error', refreshExpiredMedia, true);

// Принудительное скачивание медиафайла вместо открытия в новой вкладке
document.addEventListener('click', (event) => {
  const btn = event.target.closest('.clip__download, a[download]');
  if (!btn || !btn.href) return;
  if (btn.href.startsWith('blob:') || btn.href.startsWith('data:')) return;

  event.preventDefault();
  event.stopPropagation();
  const filename = btn.getAttribute('download') || downloadName(btn.textContent, btn.href);
  const prevText = btn.innerHTML;
  btn.style.pointerEvents = 'none';
  btn.style.opacity = '0.7';

  forceDownload(btn.href, filename).finally(() => {
    btn.style.pointerEvents = '';
    btn.style.opacity = '';
    btn.innerHTML = prevText;
  });
});


