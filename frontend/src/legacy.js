import { formatTitleForOverlay } from './titleOverlay.js';
import { hideSubtitles, showSubtitles, showSubtitleFallback, subtitlesOn } from './subtitleOverlay.js';
import {
  loadTitleStyleMeta, defaultsFor, baseSizeFor, emScaleOf, previewVars,
  rememberStyle, recallStyle, pickStyle, listPresets, savePreset, deletePreset,
} from './titleStyle.js';
import {
  colorDefaults, parseColorGrade, pickColorGrade, previewFilter,
} from './colorGrade.js';
import { GRADES, GRADE_HINT, gradeLabel } from './clipGrades.js';
import {
  devHeaders, initQuotaForm, quotaBlock, quotaRefusal, refreshQuota,
} from './quotaForm.js';
import { loadAccount, refreshAccount } from './useAccount.js';
import { errorText } from './components/auth/messages.js';
import {
  RESEND_COOLDOWN, requestResend, resendButtonLabel, resendResultText,
} from './resendMail.js';
import {
  clearJobAttempt, fetchWithTimeout, submitJob, submitRender, waitForRenderAttempt,
} from './jobRequests.js';
import { canRetryPlatform } from './retryRun.js';
import { forceDownload } from './download.js';
import { handleRenderSessionExpiry } from './renderSessionExpiry.js';

/* Оформление заголовка: умолчания приходят с сервера один раз за страницу,
   а состояние ручек живёт по карточке — клипы одного прогона можно оформить
   по-разному. */
let titleStyleMeta = null;
const titleStyles = new Map();
/* Клипы, у которых заголовок убран из кадра крестиком на вкладке «Заголовок».
   Отдельно от titleStyles, и это не случайность: оформление общее на прогон
   (syncAllStyles копирует его во все карточки) и запоминается для следующих
   прогонов (rememberStyle), а «убрать заголовок» — решение про один клип.
   В запрос прожига оно уходит режимом off (см. titleStyleForBurn). */
const titleOff = new Set();
/* История версий клипа: { versions, active }. Приходит с прогоном (сервер
   читает манифест рядом с файлом, jobs/clip_versions) и после каждого прожига,
   перекадрирования и переключения. Пара карточек одного момента — один клип,
   у них общая история. */
const clipVersions = new Map();
const colorGrades = new Map();
/* Вкладка «Субтитры» (план 2026-10-07): { enabled, style, position } клипа.
   Клип после нарезки чистый; субтитры видны предпросмотром поверх него
   (subtitleOverlay.js — libass в браузере) и ложатся в файл прожигом. Пара
   карточек одного момента — один клип, состояние у них общее. */
const subtitleStates = new Map();
const framingStates = new Map();
const CLIP_STORE = new Map();


let clipClickHandlers = null; // обработчики клика по карточкам клипов, см. конец initLegacy
let downloadClickHandler = null; // «Скачать»: один на документ, сколько бы раз ни звали initLegacy
// Выбор перед скачиванием (этап 6 субтитров): его ставит initLegacy, потому
// что знает оформление карточек, а обработчик «Скачать» живёт вне него.
// true — клик обработан выбором, файл не качаем.
let downloadGate = null;
let clipInputHandlers = null;
let cropPointerHandlers = null;
let lanePointerHandlers = null; // перетаскивание ленты трека под рамкой клипа, вкладка «Музыка»
let laneResizeHandler = null;
let footageMediaHandler = null;
let footageHoverHandler = null; // вставка в предпросмотре идёт в ногу с плеером, вкладка «Вставка»
let clipKeydownHandlers = null;
let clipChangeHandlers = null;
let railHoverHandlers = null;
let clipTimeupdateHandler = null;
let clipPauseHandler = null;
let stageCloseHandler = null; // уборка после закрытия окна результатов
let devModeHandler = null;    // слушатель peakclip:devmode из шапки, см. setDevMode
/* Слежение за прогоном переживает пересоздание initLegacy (план 2026-10-07).
   Почти весь этот файл — тело initLegacy, и каждый вызов (возврат на главную
   через SPA-переход, вкладка истории) заводит свои переменные. Интервал
   опроса прошлого вызова при этом продолжал бы тикать в старом замыкании —
   здесь лежит, как его остановить. */
let runWatchStop = null;
let runVisibilityHandler = null;
const WATCH_KEY = 'peakclip:watchRun';

export function initLegacy() {
  const translations = (typeof window !== 'undefined' && window.translations) ? window.translations : {};
  // initLegacy запускается на главной (форма запуска + окно клипа) и во
  // вкладке истории профиля, где есть только окно клипа (ClipStage). Всё, что
  // вешается на поля формы при запуске, делается только там, где форма есть:
  // иначе первый же $('url').addEventListener ронял бы всю правку в истории.
  const ON_FORM = !!document.getElementById('form-section');
  if (runWatchStop) { runWatchStop(); runWatchStop = null; }
  // Умолчания и границы ручек оформления заголовка. Если сервер не ответил,
  // карточки просто останутся без ручек — название и прожиг работают и так.
  const titleMetaReady = loadTitleStyleMeta().then(meta => { titleStyleMeta = meta; });
  const STAGE_ORDER = ['resolving','scanning','scoring','refining','moments','cutting','publishing','done'];
let poller = null;
let pollRequestInFlight = false;
let pollFails = 0;       // подряд идущие неудачные опросы, см. pollJob
let startRequestInFlight = false;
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
let disposed = false;
let activeAccountEmail = null;
let accountEpoch = 0;
let resumingJob = false;
let resumeAgain = false;
let retryRestorePending = false;

/* Сцена — окно с одной карточкой. Порядок ключей повторяет порядок дека, и
   листание ‹ › работает по нему, а не по DOM: карточки лежат в #clipsList все
   сразу, просто скрыты, и «следующая в дереве» и «следующая в деке» — разные
   вещи, как только появляются заголовки групп. */
let STAGE_KEYS = [];      // ключи карточек в порядке дека
let STAGE_KEY = null;     // какая карточка сейчас на сцене
/* Открытая вкладка инспектора одна на всё окно: настроили цвет у одного клипа
   и перелистнули — у следующего открыт тот же «Цвет». null — все свёрнуты,
   так окно и открывается. Живёт вне DOM, потому что карточка может
   пересобраться на пополнении списка. */
let STAGE_TAB = null;

/* Управление набором клипов: удаление (план управления клипами, этап 2).
   Удаление навсегда, а «передумать» даёт задержка: запрос уходит через
   DELETE_DELAY после нажатия, и «Отменить» в эти секунды его просто не шлёт.
   Ключ клипа — серверный (uid, у старых прогонов — имя файла), а в картах
   ниже перед ним стоит прогон: имя файла у двух прогонов одной записи
   совпадает. */
const DELETE_DELAY = 5000;
let SERVICE_MODE = false;     // аккаунты и база есть (/api/health → auth): удалять есть где
let RUN_SETTLED = false;      // прогон закончен — набор больше не пополняется
let RUN_COMPARISON = false;   // слепое сравнение: оценка идёт по всему набору, удалять нельзя
let LAST_CLIPS = [];          // последний список клипов с сервера, как есть
let LAST_PARTIAL = false;
const PENDING_DELETES = new Map();  // «прогон:ключ» → {timer, toast}
const GONE_CLIPS = new Set();       // «прогон:ключ» удалённых на сервере

/* Дорезка и замена (план управления клипами, этап 6). Правду о том, что
   режется, держит сервер — поле extension прогона: операции с состоянием
   pending/working/done/failed. Страница рисует по ним заготовки «Режу клип…»
   и пометки «Заменяю…», а набор клипов берёт из того же ответа: место нового
   клипа (замена — на место старого) задаёт сервер. */
let RUN_SEQUENTIAL = false;   // «подряд»: части не заменяются, дорезаются следующие
let RUN_UNION = false;        // два топа: набор только уменьшается
let EXTENSION = null;         // {id, status, ops} — активная или последняя дорезка
const OP_STATES = new Map();  // id операции → последнее виденное состояние
const LOCAL_OP_HOLD = 15000;  // сколько держать принятую операцию, которой нет в опросе
const EXT_POLL_MS = 2000;
let EXT_POLLER = null;
let EXT_POLL_BUSY = false;
let EXT_SEEN = '';            // подпись последнего применённого ответа опроса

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

/* Пока часы идут, прогон жив: .is-live включает блик полосы и кольцо у
   текущего шага, а тик часов заодно подталкивает полосу (creepBar). */
function startJobClock(startedAt) {
  // После перезахода часы идут от настоящего начала прогона (время сервера),
  // а не от момента, когда человек вернулся. Часы этой машины могут спешить
  // относительно сервера — тогда старт «в будущем» срезается до «сейчас».
  const at = startedAt ? Date.parse(startedAt) : NaN;
  jobStartedAt = Number.isFinite(at) ? Math.min(at, Date.now()) : Date.now();
  tickJobClock();
  clearInterval(jobClock);
  jobClock = setInterval(() => { tickJobClock(); creepBar(); }, 1000);
  $('status-section').classList.add('is-live');
}

/* Останавливаем на любом исходе — готово, ошибка, отмена — но последнее
   значение оставляем на экране: сколько прогон занял, это и есть результат. */
function stopJobClock() {
  clearInterval(jobClock);
  jobClock = null;
  if (jobStartedAt) tickJobClock();
  $('status-section').classList.remove('is-live');
}

/* Полоса прогона не должна замирать. Сервер двигает процент только там, где
   есть что считать по частям (куски чата, клипы нарезки), а «Оценка»,
   «Моменты найдены» и каждый клип внутри — это минута на одном числе, и со
   стороны такая полоса неотличима от зависшей. Поэтому между ответами сервера
   полоса сама подползает к концу того, что сервер сейчас делает: быстро
   вначале, всё медленнее к краю, и до края не доходит — дальше её двигает
   только сервер. Назад не едет: число меньше нарисованного просто ждёт, пока
   догонит. Процент в шапке идёт вместе с полосой.
   Диапазоны повторяют _STAGE_RANGES из app/src/progress.py. */
const STAGE_SPAN = {
  resolving: [0, 3], scanning: [3, 40], scoring: [40, 45], refining: [45, 55],
  moments: [55, 58], cutting: [58, 98], publishing: [98, 99],
};
const CREEP_SHARE = 0.9;  // какую долю шага можно проползти без новостей
const CREEP_LEAD = 6;     // но не дальше стольких процентов впереди сервера
const CREEP_RATE = 0.05;  // доля оставшегося пути за секунду
let barShown = 0;         // что нарисовано
let barTarget = 0;        // докуда можно доползти до следующего ответа

/* Конец текущего шага: у сканирования — следующий кусок чата, у нарезки —
   текущий клип, у остальных этапов — сам этап. Ожидание в очереди (idle) не
   шаг: там ползти некуда. */
function stepEnd(p) {
  const span = STAGE_SPAN[p.stage];
  if (!span) return 0;
  const [lo, hi] = span;
  const part = (done, total) => (total ? Math.min(hi, lo + (hi - lo) * done / total) : hi);
  const scan = p.scan;
  // scan остаётся в ответе и после сканирования — берём его, только пока
  // идёт его же проход.
  if (scan && ((p.stage === 'scanning' && scan.phase !== 'refine')
               || (p.stage === 'refining' && scan.phase === 'refine'))) {
    return part(scan.done + 1, scan.total);
  }
  if (p.stage === 'cutting' && p.cutting) return part(p.cutting.current, p.cutting.total);
  return hi;
}

/* Значение уходит переменной, а не width: см. #barFill в index.css. */
function drawBar(value) {
  barShown = value;
  $('barFill').style.setProperty('--fill', value / 100);
  $('stagePct').textContent = Math.floor(value) + '%';
}

function setBar(p) {
  const real = p.percent || 0;
  const end = stepEnd(p);
  barTarget = end > real ? Math.min(real + (end - real) * CREEP_SHARE, real + CREEP_LEAD) : real;
  if (real > barShown) drawBar(real);
}

function creepBar() {
  if (barTarget - barShown < 0.01) return;
  drawBar(barShown + (barTarget - barShown) * CREEP_RATE);
}

/* Новый прогон начинается с нуля сразу, без перехода: иначе 100% прошлого
   прогона отъезжали бы назад на глазах. */
function resetBar() {
  const fill = $('barFill');
  fill.style.transition = 'none';
  barTarget = 0;
  drawBar(0);
  void fill.offsetWidth;
  fill.style.transition = '';
}

function $(id) { return document.getElementById(id); }
function show(id) { $(id).classList.remove('hidden'); }
function hide(id) { $(id).classList.add('hidden'); }

const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function showBanner(text) {
  const b = $('banner');
  // Плашка есть только на главной. В истории окно правки открывается само по
  // себе, и отказ открыть прогон иначе пропал бы молча.
  if (!b) { window.alert(text); return; }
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

function pilotPauseMessage() {
  return t(currentTr(), 'js_pilot_paused',
    'Новые задачи временно приостановлены. Готовые клипы и история доступны.');
}

function healthFailureMessage(data) {
  return Array.isArray(data.missing_tools)
    ? 'Не хватает инструментов: ' + data.missing_tools.join(', ') +
      '. Пересоберите образ: docker compose up --build'
    : 'Сервис сейчас не может нарезать клипы. Мы уже знаем об этом — ' +
      'попробуйте позже.';
}

function diskSpaceMessage() {
  return t(currentTr(), 'js_disk_space_low',
    'На сервере мало свободного места. Новые задачи временно недоступны. Повторите позже.');
}

function footageBusyMessage() {
  return t(currentTr(), 'js_footage_busy',
    'Сейчас готовятся другие ролики. Повторите через несколько минут.');
}

function footageRenderBusyMessage() {
  return t(currentTr(), 'js_footage_render_busy',
    'Этот файл используется при обработке клипа. Дождитесь её завершения и повторите удаление.');
}

function renderQueueFullMessage() {
  return t(currentTr(), 'js_render_queue_full',
    'Очередь обработки клипов заполнена. Повторите через несколько минут.');
}

function renderAlreadyQueuedMessage() {
  return t(currentTr(), 'js_render_already_queued',
    'У вас уже ожидает перерисовка клипа. Дождитесь её начала и повторите.');
}

function renderQueueUnavailableMessage() {
  return t(currentTr(), 'js_render_queue_unavailable',
    'Очередь обработки клипов временно недоступна. Повторите позже.');
}

function renderResultUnavailableMessage() {
  return t(currentTr(), 'js_render_result_unavailable',
    'Не удалось найти результат перерисовки. Обновите страницу и проверьте, сохранился ли клип, прежде чем повторить запрос.');
}

function workErrorMessage(detail, fallback = '') {
  return detail === 'pilot_paused' ? pilotPauseMessage()
    : detail === 'disk_space_low' ? diskSpaceMessage()
    : detail === 'footage_busy' ? footageBusyMessage()
    : detail === 'footage_render_busy' ? footageRenderBusyMessage()
    : detail === 'render_queue_full' ? renderQueueFullMessage()
    : detail === 'render_already_queued' ? renderAlreadyQueuedMessage()
    : detail === 'render_queue_unavailable' ? renderQueueUnavailableMessage()
    : detail === 'render_result_unavailable' ? renderResultUnavailableMessage()
    : typeof detail === 'string' ? detail : fallback;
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
let PILOT_PAUSED = false;
const PILOT_PAUSE_RECHECK_MS = 30_000;
let LOCAL_ML_OK = null;  // null — health ещё не ответил, вариант пока не блокируем
let DEV_MODE = false;    // режим разработчика: переключатель в шапке, см. setDevMode

// Numbers here MUST match what the preset cards advertise in i18n.js
// (preset_best_m/preset_1_m/preset_2_m/preset_3_m, all 7 locales agree:
// 1×45с·9:16, 3×45с·9:16, 5×90с·16:9, 10×60с·9:16) — they had drifted apart,
// so a click visibly did nothing when a field already happened to sit at the
// old value.
const PRESETS = {
  // Один лучший момент — как «Шортсы», но ровно один ролик.
  best:    {top:1, maxDuration:45, ignoreStart:300, ignoreEnd:0, delay:15,
            vertical:'blur', cutQuality:'deep'},
  shorts:  {top:3, maxDuration:45, ignoreStart:300, ignoreEnd:0, delay:15,
            vertical:'blur', cutQuality:'deep'},
  classic: {top:5, maxDuration:90, ignoreStart:300, ignoreEnd:0, delay:15,
            vertical:'off', cutQuality:'deep'},
  quick:   {top:10, maxDuration:60, ignoreStart:300, ignoreEnd:0, delay:15,
            vertical:'blur', cutQuality:'deep'},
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

  document.querySelectorAll('.preset').forEach(btn => {
    const p = PRESETS[btn.dataset.preset];
    const on = !!p && Object.entries(p).every(([k, v]) =>
      typeof v === 'boolean' ? $(k).checked === v
        : (k === 'vertical' || k === 'cutQuality') ? radioValue(k) === v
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
if (ON_FORM) $('dualCut').addEventListener('change', () => syncMethod(true));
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
    if (k === 'vertical' || k === 'cutQuality') setRadio(k, v);
    else if (typeof v === 'boolean') $(k).checked = v;
    else $(k).value = v;
  });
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
if (ON_FORM) ['top', 'candidateCount', 'maxDuration', 'ignoreStart', 'ignoreEnd'].forEach(id => {
  $(id).addEventListener('input', renderStudio);
  $(id).addEventListener('change', () => { clampField($(id)); renderStudio(); });
});
if (ON_FORM) $('delay').addEventListener('input', renderStudio);
document.querySelectorAll('input[name=vertical], input[name=resolution], input[name=cutQuality]')
  .forEach(el => el.addEventListener('change', renderStudio));

/* «Как будет выглядеть» раскрывается по шагу за реальный выбор, а не всё
   сразу: четыре решения подряд (качество видео → точность нарезки → формат
   кадра → субтитры) на одном экране — то самое нагромождение, из-за
   которого терялись в форме. Ни одна карточка не подсвечена дефолтом —
   если бы что-то уже "горело зелёным", казалось бы, что выбор уже сделан
   за человека, и было непонятно, что вообще нужно нажать. Следующая группа
   открывается по `change` радио этой группы: раз ничего не выбрано заранее,
   первый же клик — это настоящий выбор, а не переклик по уже стоящей галке.
   Если человек остановится на середине цепочки и нажмёт «Запустить», запуск
   не начнётся: см. LOOK_GROUPS ниже. */
if (ON_FORM) $('resOpts').querySelectorAll('input[type=radio]').forEach(radio => {
  radio.addEventListener('change', () => {
    // На YouTube «Точность нарезки» ни на что не влияет и вообще не
    // показывается (см. переключатель платформы) — выбор качества видео
    // ведёт сразу к формату кадра, минуя эту группу.
    const nextId = radioValue('platform') === 'youtube' ? 'formatGroup' : 'qualityGroup';
    $(nextId).classList.remove('hidden');
  });
});
if (ON_FORM) [['qualityOpts', 'formatGroup'], ['vertOpts', 'subsGroup']]
  .forEach(([fromId, toId]) => {
    $(fromId).querySelectorAll('input[type=radio]').forEach(radio => {
      radio.addEventListener('change', () => $(toId).classList.remove('hidden'));
    });
  });

/* Обязательные решения блока «Как будет выглядеть». Раньше незаполненная
   группа молча получала значение при отправке: формат не выбрали — пришло
   «Как есть», качество не выбрали — 1080p, и человек узнавал об этом, только
   открыв готовый клип. Теперь «Запустить» останавливается и показывает, что
   осталось выбрать.

   Переключатель «Указать автора» не обязателен: у него есть осмысленное
   «выключено». Точность нарезки обязательна только на Twitch — на YouTube
   группы нет. Субтитров в форме нет: их настраивают у клипа после нарезки. */
const LOOK_GROUPS = [
  { radio: 'resolution', opts: 'resOpts', label: 'resLabel', reveal: null,
    name: 'lbl_resolution', fallback: 'Качество видео' },
  { radio: 'cutQuality', opts: 'qualityOpts', label: 'qualityLabel', reveal: 'qualityGroup',
    name: 'lbl_cut_quality', fallback: 'Точность нарезки',
    when: () => radioValue('platform') !== 'youtube' },
  { radio: 'vertical', opts: 'vertOpts', label: 'vertLabel', reveal: 'formatGroup',
    name: 'lbl_format', fallback: 'Формат кадра' },
];
let LOOKS_ERROR = false;   // под кнопкой сейчас висит именно этот отказ

function missingLooks() {
  return LOOK_GROUPS.filter(g => (!g.when || g.when()) && !radioValue(g.radio));
}

function markLooks(missing) {
  LOOK_GROUPS.forEach(g => {
    const off = missing.includes(g);
    $(g.opts).classList.toggle('is-missing', off);
    const label = $(g.label);
    label.classList.toggle('is-missing', off);
    if (off) label.dataset.missing = tk('err_pick_one', 'выберите вариант');
    // Группа, в которой не хватает выбора, не может оставаться спрятанной
    // за шагом цепочки: тогда было бы непонятно, где искать.
    if (off && g.reveal) $(g.reveal).classList.remove('hidden');
  });
}

function looksMessage(missing) {
  return tk('err_looks_missing', 'Осталось выбрать: {list}.')
    .replace('{list}', missing.map(g => tk(g.name, g.fallback)).join(', '));
}

/* Проверка перед запуском. false — запуск останавливается, всё уже показано. */
function checkLooks() {
  const missing = missingLooks();
  markLooks(missing);
  if (!missing.length) return true;
  LOOKS_ERROR = true;
  showStartError(looksMessage(missing));
  const first = $(missing[0].opts);
  first.scrollIntoView({ behavior: REDUCED ? 'auto' : 'smooth', block: 'center' });
  const radio = first.querySelector('input[type=radio]:not(:disabled)');
  if (radio) radio.focus({ preventScroll: true });
  return false;
}

/* Подсветка снимается сразу, как только выбор сделан (или перестал быть
   нужен — выключили вшивание, переключились на YouTube), а не при следующем
   нажатии «Запустить». Пока подсветки нет, пересчитывать нечего. */
function refreshLooks() {
  if (!LOOKS_ERROR && !document.querySelector('.segs.is-missing, .opts.is-missing')) return;
  const missing = missingLooks();
  markLooks(missing);
  if (!LOOKS_ERROR) return;
  // Список под кнопкой сокращается вместе с подсветкой: «осталось выбрать
  // качество видео» сразу после того, как его выбрали, — неправда.
  if (missing.length) {
    showStartError(looksMessage(missing));
  } else {
    LOOKS_ERROR = false;
    clearStartError();
  }
}
LOOK_GROUPS.forEach(g => {
  document.querySelectorAll(`input[name="${g.radio}"]`)
    .forEach(el => el.addEventListener('change', refreshLooks));
});
document.querySelectorAll('input[name="platform"]')
  .forEach(el => el.addEventListener('change', refreshLooks));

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
  renderDubOptions();   // названия языков — на языке интерфейса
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
  noteSubs('Распознавание речи не установлено в этой сборке, поэтому субтитров не будет ни ' +
           'файлом, ни в кадре.<br>Docker: пересоберите образ через <code>docker compose up --build</code>.<br>' +
           'Локально: <code>py -m pip install faster-whisper</code>.');
  renderStudio();
}

document.querySelectorAll('.preset')
  .forEach(b => b.addEventListener('click', () => applyPreset(b.dataset.preset)));

if (ON_FORM) $('refreshLore').addEventListener('click', async () => {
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
if (ON_FORM) $('url').addEventListener('keydown', e => {
  if (e.key === 'Enter' && !$('startBtn').disabled) { e.preventDefault(); startJob(); }
});
if (ON_FORM) $('form-section').addEventListener('keydown', e => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !$('startBtn').disabled) {
    e.preventDefault();
    startJob();
  }
});

if (ON_FORM) setDevMode(storedDevMode());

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
  const retry = $('seqRetry');
  const tr = seqTr();

  const hasVideo = !!seqVideo.duration;
  track.classList.toggle('is-empty', !hasVideo);
  hint.classList.remove('is-error');
  $('seqPlayerWrap').hidden = !hasVideo;
  retry.hidden = !seqVideo._error;
  retry.disabled = !!(seqVideo._retryAt && Date.now() < seqVideo._retryAt);

  if (!hasVideo) {
    hint.textContent = seqVideo._error
      ? tr[seqVideo._errorKind === 'busy' ? 'hint_seq_timeline_busy'
        : seqVideo._errorKind === 'limited' ? 'hint_seq_timeline_limited'
          : seqVideo._errorKind === 'unverified' ? 'hint_seq_timeline_unverified'
          : 'hint_seq_timeline_error']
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

if (ON_FORM) $('dynamicDuration').addEventListener('change', () => {
  $('dynTgl').classList.toggle('is-on', $('dynamicDuration').checked);
});

/* Подпись автора — привычка человека, а не свойство одной записи: кто
   подписывает клипы, делает это всегда. Поэтому выбор помнится между
   запусками, в отличие от параметров самого прогона. */
const SOURCE_CREDIT_KEY = 'peakclip_source_credit';
try { $('sourceCredit').checked = localStorage.getItem(SOURCE_CREDIT_KEY) === '1'; } catch { /* приватный режим */ }
if (ON_FORM) $('sourceCredit').addEventListener('change', () => {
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
  setDubTracks([]);
  renderSeqTimeline();
  try {
    const res = await fetch('/api/youtube/info?url=' + encodeURIComponent(url));
    const data = await res.json();
    if (token !== seqFetchToken) return; // a newer request superseded this one
    if (!res.ok || !data.duration) {
      const retrySeconds = Number(res.headers.get('Retry-After'));
      const fallback = res.status === 429 ? 60 : (res.status === 503 ? 10 : 0);
      const delay = Number.isFinite(retrySeconds) && retrySeconds > 0
        ? Math.min(retrySeconds, 3600) : fallback;
      seqVideo = { url, id: null, duration: null, heatmap: null, _loading: false, _error: true,
                   _errorKind: data.detail === 'email_not_verified' ? 'unverified'
                     : (res.status === 429 ? 'limited' : (res.status === 503 ? 'busy' : 'error')),
                   _retryAt: delay ? Date.now() + delay * 1000 : 0 };
      if (delay) setTimeout(() => {
        if (seqVideo.url === url && seqVideo._error && token === seqFetchToken) renderSeqTimeline();
      }, delay * 1000 + 50);
    } else {
      seqVideo = { url, id: data.id, duration: data.duration, heatmap: data.heatmap || null,
                   _loading: false, _error: false };
      setDubTracks(data.audio_tracks);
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

if (ON_FORM) $('url').addEventListener('input', maybeFetchYoutubeInfo);
if (ON_FORM) $('url').addEventListener('change', maybeFetchYoutubeInfo);
if (ON_FORM) $('seqRetry').addEventListener('click', () => {
  if ($('seqRetry').disabled) return;
  const url = $('url').value.trim();
  if (looksLikeYoutubeUrl(url)) fetchYoutubeInfo(url);
});
if (ON_FORM) window.addEventListener('focus', () => {
  // Background tabs can delay timers; refresh the button when the user returns.
  if (seqVideo._error) renderSeqTimeline();
});

/* Озвучка. У видео YouTube бывает несколько дорожек — свой дубляж автора или
   автодубляж; сервер отдаёт их в /api/youtube/info (оригинал первым, пусто,
   если дорожка одна). Выбор меняет только звук готовых клипов: моменты
   ищутся по оригиналу. Оригинал уходит пустым значением — сервер тогда
   скачивает звук как раньше. */
let dubTracks = [];
let retryAudioLanguage = null;

function dubLanguageName(code) {
  const ui = localStorage.getItem('ui_lang') || 'ru';
  try {
    const name = new Intl.DisplayNames([ui], { type: 'language' }).of(code);
    if (name && name !== code) return name.charAt(0).toLocaleUpperCase(ui) + name.slice(1);
  } catch { /* старый браузер или код, которого Intl не знает */ }
  return code;
}

function renderDubOptions() {
  const box = $('dubBox');
  const select = $('audioLanguage');
  if (!box || !select) return;
  const kept = retryAudioLanguage || select.value;
  select.innerHTML = '';
  dubTracks.forEach(track => {
    const option = document.createElement('option');
    option.value = track.original ? '' : track.language;
    option.textContent = `${dubLanguageName(track.language)} (${tk(track.original ? 'dub_original' : 'dub_dubbed')})`;
    select.appendChild(option);
  });
  if ([...select.options].some(option => option.value === kept)) select.value = kept;
  if (dubTracks.length) retryAudioLanguage = null;
  box.hidden = !(radioValue('platform') === 'youtube' && dubTracks.length > 1);
}

function setDubTracks(tracks) {
  dubTracks = Array.isArray(tracks) ? tracks : [];
  if ($('audioLanguage')) $('audioLanguage').innerHTML = '';
  renderDubOptions();
}

/* Выбранная дорожка — только если список виден и относится к ссылке в поле:
   сведения о прошлой ссылке к новой не применяются. */
function chosenAudioLanguage() {
  const box = $('dubBox');
  if (!box || box.hidden || seqVideo.url !== $('url').value.trim()) return undefined;
  return $('audioLanguage').value || undefined;
}

if (ON_FORM) document.querySelectorAll('input[name="platform"]')
  .forEach(el => el.addEventListener('change', renderDubOptions));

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
let urlWasEmpty = ON_FORM && !$('url').value.trim();
if (ON_FORM) $('url').addEventListener('paste', () => requestAnimationFrame(flashUrlField));
if (ON_FORM) $('url').addEventListener('input', e => {
  const empty = !$('url').value.trim();
  if (urlWasEmpty && !empty && e.inputType !== 'insertFromPaste') flashUrlField();
  urlWasEmpty = empty;
  // Ссылку вставили — «введите ссылку» под кнопкой больше не правда. Прочие
  // отказы (квота, пул) от ссылки не зависят и остаются до следующего нажатия.
  const err = $('startError');
  if (!empty && err && err.textContent === tk('err_no_url')) clearStartError();
});
if (ON_FORM) $('urlField').addEventListener('animationend', e => {
  if (e.animationName === 'urlbox-sweep') $('urlField').classList.remove('is-flash');
});

let pilotPauseTimer = null;
let pilotPauseRequest = null;
let pilotPauseNoticeText = null;
let pilotHealthNoticeText = null;
let pilotHealthBlocked = false;

function pilotHealthNeedsWatch() {
  return PILOT_PAUSED || pilotHealthBlocked;
}

function blockUnconfirmedPilotHealth() {
  pilotHealthBlocked = true;
  const message = healthFailureMessage({});
  pilotHealthNoticeText = message;
  showBanner(message);
  showStartError(message);
  $('startBtn').disabled = true;
  schedulePilotPauseCheck();
}

function stopPilotPauseWatch() {
  if (pilotPauseTimer !== null) clearTimeout(pilotPauseTimer);
  pilotPauseTimer = null;
}

function schedulePilotPauseCheck() {
  if (!pilotHealthNeedsWatch() || disposed || document.hidden || pilotPauseTimer !== null) return;
  pilotPauseTimer = setTimeout(() => {
    pilotPauseTimer = null;
    void checkPilotPause();
  }, PILOT_PAUSE_RECHECK_MS);
}

function setPilotPaused(paused, { healthOk = true } = {}) {
  const wasPaused = PILOT_PAUSED;
  const wasHealthBlocked = pilotHealthBlocked;
  PILOT_PAUSED = paused;
  pilotHealthBlocked = !healthOk;
  if (healthOk) {
    const banner = $('banner');
    if (banner && pilotHealthNoticeText && banner.textContent === pilotHealthNoticeText) clearBanner();
    const startError = $('startError');
    if (startError && pilotHealthNoticeText && startError.textContent === pilotHealthNoticeText) {
      clearStartError();
    }
    pilotHealthNoticeText = null;
  }
  if (paused) {
    $('startBtn').disabled = true;
    schedulePilotPauseCheck();
    return;
  }

  if (wasPaused) {
    const banner = $('banner');
    if (banner && pilotPauseNoticeText && banner.textContent === pilotPauseNoticeText) clearBanner();
    const startError = $('startError');
    if (startError && pilotPauseNoticeText && startError.textContent === pilotPauseNoticeText) {
      clearStartError();
    }
    pilotPauseNoticeText = null;
  }

  if (healthOk) {
    stopPilotPauseWatch();
    if ((wasPaused || wasHealthBlocked) && !poller && !startRequestInFlight) {
      $('startBtn').disabled = false;
    }
  } else {
    schedulePilotPauseCheck();
  }
}

async function checkPilotPause() {
  if (!ON_FORM || disposed || !pilotHealthNeedsWatch() || document.hidden) return;
  if (pilotPauseRequest) return pilotPauseRequest;
  const request = (async () => {
    try {
      const response = await fetch('/api/health');
      if (!response.ok) return;
      const data = await response.json();
      if (disposed || typeof data.pilotPaused !== 'boolean' || typeof data.ok !== 'boolean') return;
      setPilotPaused(data.pilotPaused, { healthOk: data.ok === true });
      if (data.pilotPaused) {
        pilotPauseNoticeText = pilotPauseMessage();
        showBanner(pilotPauseNoticeText);
        showStartError(pilotPauseNoticeText);
      } else if (data.ok === false) {
        const message = healthFailureMessage(data);
        pilotHealthNoticeText = message;
        showBanner(message);
        showStartError(message);
        $('startBtn').disabled = true;
      }
    } catch { /* keep the pause notice and retry on the next interval */ }
  })();
  pilotPauseRequest = request;
  try { await request; }
  finally {
    if (pilotPauseRequest === request) pilotPauseRequest = null;
    schedulePilotPauseCheck();
  }
}

function onPilotPauseVisibilityChange() {
  if (!document.hidden && pilotHealthNeedsWatch()) {
    stopPilotPauseWatch();
    void checkPilotPause();
  }
}

if (ON_FORM) document.addEventListener('visibilitychange', onPilotPauseVisibilityChange);

// Surface a broken environment immediately instead of letting the user
// paste a link and watch nothing happen.
if (ON_FORM) (async function checkHealth() {
  try {
    const response = await fetch('/api/health');
    if (!response.ok) throw new Error('health_unavailable');
    const data = await response.json();
    if (typeof data.pilotPaused !== 'boolean' || typeof data.ok !== 'boolean') {
      blockUnconfirmedPilotHealth();
      return;
    }
    setPilotPaused(data.pilotPaused, { healthOk: data.ok });
    if (data.pilotPaused) {
      pilotPauseNoticeText = pilotPauseMessage();
      showBanner(pilotPauseNoticeText);
      showStartError(pilotPauseNoticeText);
      $('startBtn').disabled = true;
    }
    if (!data.ok) {
      // Список недостающих программ и команду пересборки сервер теперь
      // показывает только владельцу машины и администратору (8.4 плана):
      // постороннему человеку это не помощь, а рассказ об устройстве
      // сервера. Ему — что сломалось у нас, а не у него.
      const broken = healthFailureMessage(data);
      pilotHealthNoticeText = broken;
      showBanner(broken);
      // Кнопка выключена — и причина должна стоять рядом с ней, а не только
      // вверху страницы: иначе внизу формы видна просто мёртвая кнопка.
      showStartError(broken);
      $('startBtn').disabled = true;
    }
    // Удалять клипы есть где только у сервиса: локальный инструмент держит
    // прогон в памяти и кнопок удаления не показывает.
    SERVICE_MODE = data.auth === true;
    syncManage();
    // Без faster-whisper пайплайн доходит до конца, но молча отдаёт клипы без
    // текста: раньше об этом знал только журнал, теперь — сама форма.
    if (data.asr === false) {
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
  } catch {
    // The frontend can remain open while the API restarts. Keep Start closed
    // and retry health until the server confirms both health and pilot state.
    if (!disposed) blockUnconfirmedPilotHealth();
  }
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
  const accountAtStart = await loadAccount();
  const accountEmailAtStart = accountAtStart?.email || null;
  const accountEpochAtStart = accountEpoch;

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
  LOOKS_ERROR = false;
  if (!checkLooks()) return;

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
  if (['twitch', 'kick'].includes(radioValue('platform'))) {
    const [min, max] = poolBounds(reranker, +$('top').value || 1);
    const count = +$('candidateCount').value;
    if (count < min || count > max) {
      showStartError(tk('err_pool_range', 'Пул кандидатов для этого метода — от {min} до {max}.')
        .replace('{min}', min).replace('{max}', max));
      $('candidateCount').focus({ preventScroll: true });
      return;
    }
  }

  // Старт «Подряд» — то, что видно в поле «Старт», а не скрытое значение:
  // поле применяется по change (уход фокуса), и запуск, не дождавшийся его
  // (Ctrl+Enter прямо из поля), отправлял прежний старт — нарезка шла с нуля,
  // хотя в поле стояло другое время. Неразборчивое время не отправляем вовсе.
  if (radioValue('platform') === 'youtube' && radioValue('mode') === 'sequential') {
    const typed = parseHMS($('seqStartText').value);
    if (typed === null) {
      $('seqStartText').classList.add('is-invalid');
      showStartError(tk('err_seq_start', 'Старт указан неверно: нужно время вида чч:мм:сс.'));
      $('seqStartText').focus({ preventScroll: true });
      return;
    }
    $('seqStartText').classList.remove('is-invalid');
    if (typed !== seqStartSeconds) setSeqStart(typed, { fromText: true });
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
    // Субтитры вшиваются в окне клипа после нарезки (план 2026-10-07):
    // нарезка их не вшивает, и в запросе этих полей больше нет.
    use_asr: true,
    refine: radioValue('cutQuality') === 'deep',
    // Качество и формат обязательны (checkLooks выше), подставлять за
    // человека нечего.
    vertical: radioValue('vertical'),
    resolution: radioValue('resolution'),
    // Модель распознавания одна — large-v3-turbo; старую (small) сняли из формы.
    asr_model: 'large-v3-turbo',
    platform: radioValue('platform'),
    mode: radioValue('platform') === 'youtube' ? radioValue('mode') : 'highlights',
    seq_start: +$('seqStart').value,
    dynamic_duration: $('dynamicDuration').checked,
    source_credit: $('sourceCredit').checked,
    audio_language: chosenAudioLanguage(),
  };
  resetRunView({ platform: body.platform, burnSubs: body.burn_subs, vertical: body.vertical });
  startRequestInFlight = true;
  $('status-section').scrollIntoView({ behavior: REDUCED ? 'auto' : 'smooth', block: 'start' });

  let res;
  let data;
  try {
    res = await submitJob('/api/jobs', body, {
      actor: accountAtStart?.id || accountAtStart?.email,
      // devHeaders — режим разработчика: сервер снимет лимиты, если разрешено.
      headers: devHeaders(),
    });
    data = await res.json();
  } catch {
    if (disposed || accountEmailAtStart !== activeAccountEmail
        || accountEpochAtStart !== accountEpoch) return;
    // The HTTP reply can be lost after the server accepted the job. Check the
    // owner's active job before turning the form back on; the stored attempt
    // keeps its Idempotency-Key for a deliberate retry with the same settings.
    if (await resumeActiveJob()) {
      startRequestInFlight = false;
      return;
    }
    if (disposed || accountEpochAtStart !== accountEpoch) return;
    startRequestInFlight = false;
    hide('status-section');
    $('startBtn').disabled = pilotHealthNeedsWatch();
    showStartError(tk('js_start_connection_lost',
      'Связь прервалась. Задача могла быть принята. Проверьте историю перед повторным запуском.'));
    return;
  }
  if (disposed || accountEmailAtStart !== activeAccountEmail
      || accountEpochAtStart !== accountEpoch) return;
  startRequestInFlight = false;

  if (!res.ok) {
    if (data.detail === 'pilot_paused') {
      setPilotPaused(true);
      pilotPauseNoticeText = pilotPauseMessage();
    }
    $('startBtn').disabled = pilotHealthNeedsWatch();
    // Прогон у человека уже идёт (один активный на аккаунт) — показываем его,
    // а не отказ: раньше это был тупик, прогон шёл, а увидеть его было негде.
    if (res.status === 409 && await resumeRun({ conflict: true })) return;
    if (disposed || accountEpochAtStart !== accountEpoch) return;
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
    showStartError(detail === 'pilot_paused' ? pilotPauseMessage()
                   : detail === 'disk_space_low' ? diskSpaceMessage()
                   : detail === 'queue_full' ? renderQueueFullMessage()
                   : detail === 'queue_unavailable' ? renderQueueUnavailableMessage()
                   : res.status === 402 ? quotaRefusal(detail)
                   : (errorText(tk, detail) || detail || tk('err_start')),
                   // Адрес не подтверждён — рядом с отказом сразу кнопка
                   // нового письма, а не отсылка искать её где-то ещё.
                   { resend: detail === 'email_not_verified' });
    return;
  }

  watchRun(data.job_id, null);
}

/* Экран прогона в исходное состояние: новый запуск и возвращение к идущему
   прогону начинают с одного и того же чистого листа. Параметры — то, что
   страница ждёт от результата (вшитые субтитры, формат) и чем подписывает
   график (площадка). */
function resetRunView({ platform, burnSubs, vertical }) {
  LAST_BURN = !!burnSubs;
  LAST_VERTICAL = vertical || 'off';

  $('startBtn').disabled = true;
  show('status-section');
  resetReveal();
  hide('clips-section');
  hide('plot-section');
  $('plotImg').removeAttribute('src');
  $('momentsTrack').innerHTML = '';
  $('momentsAxis').innerHTML = '';
  $('momentsReadout').textContent = '';
  $('momentsPlot').innerHTML = '';
  _lastMoments = null;
  _pinnedMoment = null;
  _signal = null;
  _momentsKey = '';
  _peaksSource = platform || '';
  // Новый прогон — новые клипы: окно предыдущего закрывается до того, как из
  // него вынут карточку, иначе оно осталось бы висеть пустым.
  closeStage();
  STAGE_KEYS = [];
  $('clipsList').innerHTML = '';
  $('clipDeck').innerHTML = '';
  clearVerdict();
  // Ключи карточек теперь держатся за candidate_id прошлого прогона: без
  // очистки карта росла бы от запуска к запуску.
  titleStyles.clear();
  titleOff.clear();
  clipVersions.clear();
  colorGrades.clear();
  subtitleStates.clear();
  bakedDecor.clear();
  RENDERED_CLIPS = 0;
  // Набор нового прогона пополняется до самого конца: удалять из него можно
  // только потом. Отложенные удаления прошлого прогона доходят сами — у
  // каждого свой прогон в ключе.
  LAST_CLIPS = [];
  RUN_SETTLED = false;
  RUN_COMPARISON = false;
  RUN_SEQUENTIAL = false;
  RUN_UNION = false;
  stopExtensionWatch();
  EXTENSION = null;
  OP_STATES.clear();
  closeMoments();
  syncManage();
  $('log').textContent = '';
  $('stageText').textContent = tk('status_running');
  $('stageTime').textContent = '0:00';
  // После clearStatusFailure: под .is-failed полоса залита целиком, и снятие
  // класса после сброса проиграло бы отъезд от 100% к нулю.
  clearStatusFailure();
  resetBar();
  setRunNote(null);
}

/* Следить за прогоном: кнопка «Остановить», часы, опрос, метка «за этим
   прогоном следили». Общая для нового запуска и для возвращения к идущему
   прогону после перезахода (план 2026-10-07). `startedAt` — время старта по
   серверу; у нового запуска его нет, и часы идут от ответа сервера. */
function watchRun(jobId, startedAt) {
  CURRENT_JOB = jobId;
  CURRENT_RUN_ID = null;
  window.dispatchEvent(new Event('peakclip:job-created'));
  const cBtn = $('cancelBtn');
  if (cBtn) {
    cBtn.style.display = 'inline-block';
    cBtn.disabled = false;
    cBtn.textContent = tk('btn_cancel', 'Остановить');
  }

  startJobClock(startedAt);
  LOG_LINES = [];
  LOG_AT = 0;
  pollFails = 0;
  stopRunWatch();
  poller = setInterval(() => pollJob(jobId), 1200);
  runWatchStop = stopRunWatch;
  // Вкладка вернулась из фона — опрос сразу, а не через пропущенные такты.
  if (runVisibilityHandler) document.removeEventListener('visibilitychange', runVisibilityHandler);
  runVisibilityHandler = () => {
    if (!document.hidden && poller && CURRENT_JOB === jobId) pollJob(jobId);
  };
  document.addEventListener('visibilitychange', runVisibilityHandler);
  rememberRun(jobId);
  announceRun(jobId, true);
  if (!startedAt) setRunNote('live');
}

function stopRunWatch() {
  if (poller) { clearInterval(poller); poller = null; }
}

/* Метка «за этим прогоном следила страница». По ней главная, открытая
   заново, показывает итог прогона, закончившегося в отсутствие человека, —
   один раз, как если бы он не уходил. Аккаунт в метке: на общем компьютере
   чужой прогон не всплывёт (сервер и так ответил бы 404). */
let watchOwner = null;

/* Чей прогон — отпечаток адреса, а не сам адрес: держать почту в
   localStorage ради сравнения «тот же человек или нет» незачем. */
function ownerTag(account) {
  const email = account && account.email;
  if (!email) return null;
  let hash = 5381;
  for (const ch of email) hash = ((hash * 33) ^ ch.codePointAt(0)) >>> 0;
  return hash.toString(36);
}

function rememberRun(jobId) {
  const epoch = accountEpoch;
  loadAccount().then((account) => {
    if (disposed || epoch !== accountEpoch) return;
    watchOwner = ownerTag(account);
    try {
      localStorage.setItem(WATCH_KEY, JSON.stringify({ job: jobId, owner: watchOwner }));
    } catch { /* хранилище закрыто — итог просто не покажется повторно */ }
  });
}

function forgetRun(jobId) {
  try {
    const saved = JSON.parse(localStorage.getItem(WATCH_KEY) || 'null');
    if (!jobId || !saved || saved.job === jobId) localStorage.removeItem(WATCH_KEY);
  } catch { /* нечего забывать */ }
}

function watchedRun() {
  try {
    const saved = JSON.parse(localStorage.getItem(WATCH_KEY) || 'null');
    if (!saved || !saved.job) return null;
    if ((saved.owner || null) !== (watchOwner || null)) {
      localStorage.removeItem(WATCH_KEY);
      return null;
    }
    return saved.job;
  } catch {
    return null;
  }
}

/* Шапка сайта держит точку «идёт нарезка» у пункта «История». Сама она
   спрашивает сервер редко, а о начале и конце прогона узнаёт отсюда сразу. */
function announceRun(jobId, active) {
  window.dispatchEvent(new CustomEvent('peakclip:run', { detail: { jobId, active } }));
}

/* Строка под полосой. live — «можно закрыть вкладку»; resumed — то же плюс
   «это тот самый прогон, начатый тогда-то»; conflict — нажали «Запустить»,
   а прогон уже идёт; finished — прогон закончился, пока человека не было.
   Ссылка на историю — настоящая: клипы идущего прогона появляются и там. */
let runNoteShown = null;   // {kind, startedAt} — для смены языка на лету

function setRunNote(kind, startedAt) {
  runNoteShown = kind ? { kind, startedAt } : null;
  const note = $('runNote');
  if (!note) return;
  if (!kind) {
    note.replaceChildren();
    note.classList.add('hidden');
    return;
  }
  const texts = {
    live: ['run_note_live', 'Можно закрыть вкладку: нарезка продолжится на сервере, а клипы появятся в {history}.'],
    resumed: ['run_note_resumed', 'Вы вернулись к нарезке, начатой в {time}. Её можно снова закрыть: она идёт на сервере, а клипы появляются и в {history}.'],
    conflict: ['run_note_conflict', 'У вас уже идёт нарезка, вот она. Новую можно запустить, когда эта закончится. Клипы появляются и в {history}.'],
    finished: ['run_note_finished', 'Эта нарезка закончилась, пока вас не было. Её клипы есть и в {history}.'],
  };
  const [key, fallback] = texts[kind] || texts.live;
  let time = '';
  const at = startedAt ? new Date(startedAt) : null;
  if (at && !isNaN(at)) {
    time = at.toLocaleTimeString(localStorage.getItem('ui_lang') || 'ru',
                                 { hour: '2-digit', minute: '2-digit' });
  }
  const parts = tk(key, fallback).replace('{time}', time).split('{history}');
  const nodes = [];
  parts.forEach((part, i) => {
    if (part) nodes.push(document.createTextNode(part));
    if (i < parts.length - 1) {
      const link = document.createElement('a');
      link.className = 'run-note__link';
      link.href = '/profile?tab=history';
      link.textContent = tk('run_note_history', 'истории');
      nodes.push(link);
    }
  });
  note.replaceChildren(...nodes);
  note.dataset.kind = kind;
  note.classList.remove('hidden');
}

/* Вернуться к прогону, который не прерывался (план 2026-10-07).

   Перезагрузка вкладки уносит только память страницы: прогон живёт в базе и
   в очереди и идёт дальше. Сервер знает, есть ли у человека идущий прогон, —
   спрашиваем его. Нет идущего, но страница следила за прогоном до ухода — он
   закончился в отсутствие человека, и итог показывается один раз.
   Возвращает true, если прогон показан. */
async function resumeRun({ conflict = false } = {}) {
  if (!ON_FORM || !$('status-section')) return false;
  if (poller && CURRENT_JOB && !conflict) return true;
  const epoch = accountEpoch;
  watchOwner = ownerTag(await loadAccount());
  if (disposed || epoch !== accountEpoch) return false;

  let active = null;
  try {
    const res = await fetch('/api/jobs/active');
    if (res.ok) active = (await res.json()).job || null;
  } catch { /* сервер не ответил — возвращаться не к чему */ }

  if (disposed || epoch !== accountEpoch) return false;

  if (active && active.kind === 'extend') {
    // Идёт дорезка готового прогона: он законченный, а ход дорезки покажет
    // её собственный опрос (EXT_POLLER) — тот же путь, что и без перезахода.
    return showFinishedRun(active.parent_id, { quiet: true });
  }
  if (active) {
    restoreRunView(active, conflict ? 'conflict' : 'resumed');
    return true;
  }
  if (conflict) return false;
  const watched = watchedRun();
  return watched ? showFinishedRun(watched) : false;
}

function restoreRunView(job, note) {
  const params = job.params || {};
  resetRunView({ platform: params.platform, burnSubs: params.burn_subs, vertical: params.vertical });
  const started = job.started_at || job.queued_at;
  watchRun(job.job_id, started);
  setRunNote(note, started);
  // Сразу, а не через такт интервала: человек вернулся посмотреть, а не ждать.
  pollJob(job.job_id);
  if (note === 'conflict' || location.hash === '#run') {
    $('status-section').scrollIntoView({ behavior: REDUCED ? 'auto' : 'smooth', block: 'start' });
  }
}

/* Итог прогона, закончившегося в отсутствие человека: тот же экран, что
   показал бы последний опрос, — шаги, график, клипы или причина сбоя. */
async function showFinishedRun(jobId, { quiet = false } = {}) {
  if (!jobId) return false;
  const epoch = accountEpoch;
  let data;
  try {
    const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`);
    if (disposed || epoch !== accountEpoch) return false;
    if (!res.ok) {
      if (res.status === 404 || res.status === 401) forgetRun(jobId);
      return false;
    }
    data = await res.json();
  } catch {
    return false;
  }
  if (disposed || epoch !== accountEpoch) return false;
  const job = data.job || {};
  if (data.status === 'queued' || data.status === 'running' || data.status === 'publishing') {
    restoreRunView({ ...job, job_id: jobId }, 'resumed');
    return true;
  }
  const params = job.params || {};
  resetRunView({ platform: params.platform, burnSubs: params.burn_subs, vertical: params.vertical });
  CURRENT_JOB = jobId;
  LOG_LINES = [];
  LOG_AT = 0;
  const from = Date.parse(job.started_at || job.queued_at || '');
  const to = Date.parse(job.finished_at || '');
  jobStartedAt = Number.isFinite(from) ? from : 0;
  applyJobState(jobId, data);
  if (Number.isFinite(from) && Number.isFinite(to)) {
    $('stageTime').textContent = humanElapsed(to - from);
  }
  if (!quiet) setRunNote('finished');
  forgetRun(jobId);
  return true;
}

async function resumeActiveJob() {
  if (!ON_FORM || disposed || poller) return Boolean(poller);
  if (resumingJob) { resumeAgain = true; return false; }
  resumingJob = true;
  const email = activeAccountEmail;
  const epoch = accountEpoch;
  try {
    const active = await fetchWithTimeout('/api/account/active-job', {}, 8_000,
      async (response) => response.ok ? response.json() : null);
    if (!active) return false;
    const { job } = active;
    if (!job || disposed || poller || email !== activeAccountEmail
        || epoch !== accountEpoch) return false;
    const account = await loadAccount();
    if (disposed || epoch !== accountEpoch) return false;
    clearJobAttempt(account?.id || email);
    clearStartError();
    CURRENT_JOB = job.jobId;
    CURRENT_RUN_ID = null;
    LOG_LINES = [];
    LOG_AT = 0;
    RENDERED_CLIPS = 0;
    $('log').textContent = '';
    hide('clips-section');
    hide('plot-section');
    show('status-section');
    clearStatusFailure();
    $('startBtn').disabled = true;
    $('stageText').textContent = job.status === 'queued'
      ? tk('active_job_queued', 'Задача в очереди')
      : job.status === 'publishing'
        ? tk('status_publishing', 'Публикую готовые клипы…')
        : tk('status_running');
    $('stagePct').textContent = job.percent + '%';
    $('barFill').style.width = job.percent + '%';
    const cancel = $('cancelBtn');
    if (cancel) {
      cancel.style.display = 'inline-block';
      cancel.disabled = false;
      cancel.textContent = tk('btn_cancel', 'Остановить');
    }
    startJobClock(job.queuedAt);
    const stillActive = await pollJob(job.jobId);
    if (!disposed && epoch === accountEpoch && stillActive) {
      poller = setInterval(() => pollJob(job.jobId), 1200);
    }
    return true;
  } catch {
    // The next page visit or account event can retry.
    return false;
  }
  finally {
    resumingJob = false;
    if (resumeAgain && !disposed) {
      resumeAgain = false;
      resumeActiveJob();
    }
  }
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
/* Источник кривой запоминается при запуске: у Twitch это активность чата, у
   YouTube — карта повторов. Переключатель платформы в форме человек может
   тронуть посреди прогона, и заголовок графика не должен меняться вместе с ним. */
let _peaksSource = '';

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

   Номера моментов живут в своей полосе над кривой (.peakchart__pins), поэтому
   сверху нужен только воздух под кружок самой высокой точки: он сидит НА
   кривой, и без запаса его срезал бы край. Снизу столько же — под основание. */
const CHART_TOP = 7;
const CHART_BASE = 97;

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
  const area = `${line} L1000,${CHART_BASE} L0,${CHART_BASE} Z`;
  return { line, area };
}

/* Обычный уровень записи — медиана кривой. Без него «высоко» читается только
   в сравнении с соседями, а с ним видно, насколько пик поднялся над фоном.
   Медиана, а не среднее: среднее тянут вверх те самые пики, которые с ним и
   сравнивают. */
function chartMedian(values) {
  const sorted = (values || []).map(Number).filter(v => isFinite(v)).sort((a, b) => a - b);
  if (!sorted.length) return 0;
  const mid = sorted.length >> 1;
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

/* Шкала: основание, обычный уровень и три вертикали на четвертях записи — тех
   же, что подписаны на оси времени. По вертикалям пик сопоставляется со временем
   без наведения. Горизонтальной сетки нет: высоту читают относительно обычного
   уровня, а лишние линии складывались бы в штриховку и спорили с кривой. */
function chartGrid(median) {
  const quarters = [250, 500, 750].map(x =>
    `<line class="peakchart__grid" x1="${x}" y1="0" x2="${x}" y2="${CHART_BASE}"
      vector-effect="non-scaling-stroke"/>`).join('');
  const base = `<line class="peakchart__base" x1="0" y1="${CHART_BASE}" x2="1000" y2="${CHART_BASE}"
      vector-effect="non-scaling-stroke"/>`;
  if (!(median > 0)) return quarters + base;
  const y = chartY(median).toFixed(2);
  return quarters + base + `<line class="peakchart__typical" x1="0" y1="${y}" x2="1000" y2="${y}"
      vector-effect="non-scaling-stroke"/>`;
}

/* Окно клипа: отрезок записи [from, to], который стал клипом.

   Здесь была ловушка. Окно реакции (clip_start..clip_end) — настоящее
   измерение, но сорок секунд на четырёхчасовой записи это 0.29% ширины:
   честный отрезок уходил в пол видимости. Поэтому у окна есть наименьшая
   видимая ширина CLIP_MIN — это метка места, а не длительность (её говорит
   строка подробностей). Когда окно шире (короткая запись, длинный клип), оно
   рисуется в настоящих границах. */
const CLIP_MIN = 4;   // единицы viewBox: ~4px при ширине графика 1000

function momentWindow(m, total) {
  const at = momentSeconds(m);
  let from = typeof m.from === 'number' ? m.from : null;
  let to = typeof m.to === 'number' ? m.to : null;
  if (from === null || to === null || !(to > from)) {
    const span = Number(m.span) || 0;
    from = at - span / 2;
    to = at + span / 2;
  }
  const w = Math.max(CLIP_MIN, ((to - from) / total) * 1000);
  const centre = ((from + to) / 2 / total) * 1000;
  return { x: Math.max(0, Math.min(1000 - w, centre - w / 2)), w };
}

/* Окна клипов вырезают из кривой яркий дубль заливки и линии: на записи видно,
   какие её куски стали клипами, и это та же кривая, а не полоса поверх неё. */
function clipWindows(list, total) {
  if (!(total > 0)) return '';
  const rects = list.map(m => {
    const { x, w } = momentWindow(m, total);
    return `<rect x="${x.toFixed(2)}" y="0" width="${w.toFixed(2)}" height="100"/>`;
  }).join('');
  return `<defs><clipPath id="peakClipWin">${rects}</clipPath></defs>`;
}

/* Значение сигнала в момент времени — по нему точка пика садится на кривую. */
function signalAt(seconds, total) {
  const values = _signal && _signal.values;
  if (!values || !values.length || !(total > 0)) return null;
  const i = Math.round((seconds / total) * (values.length - 1));
  return values[Math.max(0, Math.min(values.length - 1, i))];
}

/* Длина записи, в шкале которой нарисован график. Её же берут перекрестие и
   подсветка выбранного момента: шкала у всех слоёв обязана быть одна. */
let _chartTotal = 0;
/* Момент, который сейчас показан в строке подробностей: выбранный или тот,
   на который наведён указатель. */
let _shownMoment = null;

function selectedMoment() {
  return _pinnedMoment != null && _lastMoments && _lastMoments[_pinnedMoment] ? _pinnedMoment : 0;
}

/* Шапка графика говорит, что за кривая перед человеком. У Twitch это
   активность чата, у YouTube — карта повторов, у старых прогонов и
   хронологического режима кривой нет вовсе, и тогда высота отметки — это
   относительная сила момента. Одинаковая подпись на всё врала бы в двух
   случаях из трёх. */
function renderChartHead(source, hasCurve, tr) {
  const replays = source === 'youtube';
  const kind = !hasCurve ? 'plain' : (replays ? 'replays' : 'chat');
  const titles = {
    chat: ['peaks_title_chat', 'Активность чата по ходу записи'],
    replays: ['peaks_title_replays', 'Повторные просмотры по ходу записи'],
    plain: ['peaks_title_plain', 'Найденные моменты'],
  };
  const ledes = {
    chat: ['peaks_lede_chat', 'Чем выше кривая, тем сильнее чат реагировал на происходящее.'],
    replays: ['peaks_lede_replays', 'Чем выше кривая, тем чаще зрители пересматривали это место.'],
    plain: ['peaks_lede_plain', 'Чем выше отметка, тем сильнее момент среди найденных.'],
  };
  const title = $('momentsTitle');
  const lede = $('momentsLede');
  const keyCurve = $('momentsKeyCurve');
  if (title) title.textContent = t(tr, titles[kind][0], titles[kind][1]);
  if (lede) {
    lede.textContent = `${t(tr, ledes[kind][0], ledes[kind][1])} ${t(tr, 'peaks_lede_pins',
      'Номерами отмечены моменты, из которых сделаны клипы, по убыванию силы. Нажмите на номер, чтобы открыть клип.')}`;
  }
  if (keyCurve) {
    keyCurve.textContent = replays
      ? t(tr, 'peaks_key_replays', 'Повторы')
      : t(tr, 'peaks_key_chat', 'Активность чата');
  }
}

/* Отметка момента — одна кнопка во всю высоту от номера до точки на кривой.
   Цель нажатия поэтому крупная: попасть можно и по номеру, и по самому пику.
   Номер — место в рейтинге, тот же, что у карточки клипа ниже. */
function pinMarkup(m, i, total, value, tr) {
  const at = momentSeconds(m);
  const f = Math.min(1, Math.max(0, at / total));
  const label = `${t(tr, 'js_rank', 'Место')} ${m.index}, ${m.time}. ${momentReadout(m, tr)}`;
  return `<button type="button" class="peakpin${m.index === 1 ? ' peakpin--top' : ''}"
      style="--at:${(f * 100).toFixed(3)}%; --f:${f.toFixed(4)}; --yf:${(chartY(value) / 100).toFixed(4)}"
      data-moment="${i}" data-f="${f.toFixed(4)}" aria-label="${esc(label)}"><span
      class="peakpin__badge" aria-hidden="true">${esc(m.index)}</span><i
      class="peakpin__stem" aria-hidden="true"></i><i class="peakpin__dot" aria-hidden="true"></i></button>`;
}

/* Раскладка номеров по рядам. Два момента в минуте друг от друга на
   четырёхчасовой записи — это семь пикселей, и номера легли бы друг на друга.
   Тогда соседний номер поднимается рядом выше, а ножка удлиняется до своей
   точки. Рядов до трёх: двух не хватает на телефоне, где восемь моментов
   делят 290 пикселей. Считается в пикселях, поэтому заново — при каждой смене
   ширины (watchPins); у закрытой полки ширины нет, и раскладка ждёт её
   открытия. */
const PIN_GAP = 24;      // ширина номера с зазором, px
const PIN_LANES = 3;

let _pinsWidth = 0;

function layoutPins() {
  const track = $('momentsTrack');
  const frame = $('momentsFrame');
  if (!track || !frame) return;
  const width = track.clientWidth;
  if (!width) return;
  _pinsWidth = width;
  const pins = Array.from(track.querySelectorAll('.peakpin'))
    .map(el => ({ el, x: Number(el.dataset.f) * width }))
    .sort((a, b) => a.x - b.x);
  const last = new Array(PIN_LANES).fill(-Infinity);
  let lanes = 1;
  pins.forEach(pin => {
    let lane = last.findIndex(x => pin.x - x >= PIN_GAP);
    // Не влез ни в один ряд (очень плотная запись на узком экране): кладём
    // туда, где сосед дальше. Кольцо цветом подложки разведёт два номера.
    if (lane < 0) lane = last.indexOf(Math.min(...last));
    last[lane] = pin.x;
    lanes = Math.max(lanes, lane + 1);
    pin.el.style.setProperty('--lane', lane);
  });
  frame.style.setProperty('--lanes', lanes);
}

let _pinsObserver = null;
let _pinsObserved = null;

function watchPins(track) {
  if (typeof ResizeObserver === 'undefined' || _pinsObserved === track) return;
  if (_pinsObserver) _pinsObserver.disconnect();
  _pinsObserver = new ResizeObserver(entries => {
    const width = Math.round(entries[0].contentRect.width);
    if (width && width !== Math.round(_pinsWidth)) layoutPins();
  });
  _pinsObserver.observe(track);
  _pinsObserved = track;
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

  const source = _peaksSource || radioValue('platform') || 'twitch';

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
    source,
  ].join('|');
  if (key === _momentsKey) return;
  _momentsKey = key;

  // Длину записи предпочитаем ту, что пришла вместе с сигналом: кривая
  // нарисована ровно на ней, и отметки обязаны лежать в той же шкале.
  const lastAt = list.reduce((max, m) => Math.max(max, momentSeconds(m)), 0);
  const total = (_signal && _signal.duration) || (_vodDuration > lastAt ? _vodDuration : 0)
                || lastAt * 1.04 || 1;
  _chartTotal = total;

  const values = _signal && _signal.values;
  const paths = chartPaths(values);
  if (plot) {
    // Порядок слоёв снизу вверх: сетка и обычный уровень, заливка, её яркий
    // дубль в окнах клипов, линия и её яркий дубль. Окна вырезаны из самой
    // кривой, а не положены поверх: они размечают запись, а не заслоняют её.
    plot.innerHTML = paths
      ? clipWindows(list, total) + chartGrid(chartMedian(values)) + `
      <path class="peakchart__area" d="${paths.area}"/>
      <path class="peakchart__area peakchart__area--clip" d="${paths.area}" clip-path="url(#peakClipWin)"/>
      <path class="peakchart__line" d="${paths.line}" vector-effect="non-scaling-stroke"/>
      <path class="peakchart__line peakchart__line--clip" d="${paths.line}"
        clip-path="url(#peakClipWin)" vector-effect="non-scaling-stroke"/>`
      : chartGrid(0);
  }
  const root = $('momentsRail');
  if (root) root.classList.toggle('has-curve', !!paths);
  renderChartHead(source, !!paths, tr);

  // Без кривой (старый прогон, хронологический режим) точка садится на высоту
  // по относительной силе — график читается как леденцовый, а не ломается.
  const levels = momentLevels(list);
  track.innerHTML = list.map((m, i) =>
    pinMarkup(m, i, total, paths ? signalAt(momentSeconds(m), total) : levels[i], tr)).join('');
  watchPins(track);
  layoutPins();

  // Ось: начало, четверти, конец — те же точки, что вертикали сетки. На узком
  // экране четверти прячутся (CSS), остаются три подписи.
  axis.innerHTML = [0, 0.25, 0.5, 0.75, 1].map((f, i) => {
    const edge = i === 0 ? ' peakchart__tick--start' : i === 4 ? ' peakchart__tick--end' : '';
    const quarter = i % 2 ? ' peakchart__tick--q' : '';
    return `<span class="peakchart__tick${edge}${quarter}" style="--f:${f}">${clock(total * f)}</span>`;
  }).join('');

  const count = $('momentsCount');
  if (count) count.textContent = String(list.length);

  showMomentReadout(selectedMoment(), tr);
}

/* Подсветка показанного момента: его номер, ножка и точка — кислотные, а
   под окном клипа встаёт мягкий столб света. Столб гаснет к краям и шире
   самого окна: он отмечает МЕСТО, а длительность говорит строка подробностей. */
function markActive(idx) {
  const track = $('momentsTrack');
  if (track) {
    track.querySelectorAll('.peakpin').forEach(btn => {
      btn.classList.toggle('is-on', Number(btn.dataset.moment) === idx);
    });
  }
  const spot = $('momentsSpot');
  if (!spot) return;
  const list = _lastMoments;
  if (!list || !list[idx] || !(_chartTotal > 0)) {
    spot.classList.remove('is-on');
    return;
  }
  const { x, w } = momentWindow(list[idx], _chartTotal);
  spot.style.setProperty('--f', ((x + w / 2) / 1000).toFixed(4));
  spot.style.setProperty('--w', (w / 1000).toFixed(4));
  spot.classList.add('is-on');
}

/* Факт строки подробностей: шаблон из словаря с {n}, число в нём выделено.
   Порядок слов в языках разный («клип 45 с» / «45 s clip»), поэтому число
   подставляется в шаблон, а не приклеивается спереди. */
function momentFact(template, value) {
  const el = document.createElement('span');
  el.className = 'peakchart__fact';
  const parts = String(template).split('{n}');
  parts.forEach((part, i) => {
    if (part) el.append(part);
    if (i < parts.length - 1) {
      const b = document.createElement('b');
      b.textContent = value;
      el.append(b);
    }
  });
  return el;
}

function momentDetail(m, tr) {
  const badge = document.createElement('span');
  badge.className = 'peakchart__badge';
  badge.textContent = String(m.index);
  const time = document.createElement('span');
  time.className = 'peakchart__time';
  time.textContent = m.time;
  const facts = document.createElement('span');
  facts.className = 'peakchart__facts';
  if (m.span) {
    facts.append(momentFact(t(tr, 'peaks_fact_clip', 'клип {n}'), `${m.span} ${t(tr, 'js_sec', 'с')}`));
  }
  if (m.mode === 'sequential') {
    facts.append(momentFact(t(tr, 'hype_sequential', 'По порядку'), ''));
  } else {
    // Процентиль и число отреагировавших различают моменты куда лучше, чем z:
    // они не упираются в потолок и меряют разные вещи (место в записи и
    // сколько живых людей откликнулось).
    if (typeof m.percentile === 'number') {
      facts.append(momentFact(t(tr, 'peaks_fact_stronger', 'сильнее {n} записи'),
        `${Math.round(m.percentile * 100)}%`));
    }
    if (typeof m.reactors === 'number' && m.reactors > 0) {
      facts.append(momentFact(t(tr, 'peaks_fact_reactors', '{n} в реакции'), String(Math.round(m.reactors))));
    }
  }
  // Название главы — данные извне (YouTube), поэтому только textContent.
  if (m.chapter_title) {
    const chapter = document.createElement('span');
    chapter.className = 'peakchart__fact peakchart__fact--chapter';
    chapter.textContent = m.chapter_title;
    chapter.title = m.chapter_title;
    facts.append(chapter);
  }
  return [badge, time, facts];
}

function showMomentReadout(idx, tr) {
  const out = $('momentsReadout');
  const list = _lastMoments;
  if (!out || !list || !list[idx]) return;
  _shownMoment = idx;
  out.replaceChildren(...momentDetail(list[idx], tr || currentTr()));
  markActive(idx);
  syncMomentNav();
}

/* Стрелки листают моменты по месту в рейтинге и выбирают их. Это путь к
   подробностям без наведения: на телефоне наведения нет, а нажатие на номер
   сразу открывает клип. */
function syncMomentNav() {
  const list = _lastMoments;
  const sel = selectedMoment();
  const prev = $('momentsPrev');
  const next = $('momentsNext');
  if (prev) prev.disabled = !list || sel <= 0;
  if (next) next.disabled = !list || sel >= list.length - 1;
  syncMomentOpen();
}

function stepMoment(dir) {
  const list = _lastMoments;
  if (!list || !list.length) return;
  _pinnedMoment = Math.max(0, Math.min(list.length - 1, selectedMoment() + dir));
  showMomentReadout(_pinnedMoment);
}

/* Связь по времени события: единственное, что у момента и карточки клипа
   заведомо общее. Сравниваются секунды, а не строки: границы клипа по пути
   округляются, и требовать совпадения до символа значило бы не найти карточку
   почти никогда. Не нашлось в пределах трёх секунд — клипа этого момента нет
   (ещё режется или не попал в отбор). */
function momentCard(idx) {
  const list = _lastMoments;
  if (!list || !list[idx]) return null;
  const target = Math.round(momentSeconds(list[idx]));
  let card = null;
  let best = Infinity;
  document.querySelectorAll('#clipsList .clip[data-event-sec]').forEach(node => {
    const diff = Math.abs(Number(node.dataset.eventSec) - target);
    if (diff < best) { best = diff; card = node; }
  });
  return card && best <= 3 ? card : null;
}

/* Кнопка «Открыть клип» есть, только когда клип показанного момента уже готов:
   моменты приходят раньше нарезки, и кнопка в никуда хуже её отсутствия.
   Зовётся и из renderClips — клипы появляются по одному. */
function syncMomentOpen() {
  const btn = $('momentsOpen');
  if (!btn) return;
  const idx = _shownMoment != null ? _shownMoment : selectedMoment();
  btn.hidden = !momentCard(idx);
}

function openMomentClip(idx) {
  const card = momentCard(idx);
  if (card) openStage(card.dataset.clipKey);
}

/* Наведение и фокус показывают момент в строке подробностей, клик его
   выбирает и открывает клип. Раньше «Найденные пики» и «Готовые клипы» были
   двумя несвязанными списками про одни и те же моменты. */
function handleMomentPointer(e) {
  const btn = e.target.closest && e.target.closest('.peakpin');
  if (!btn) return;
  hideChartCursor();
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
  // было некуда, поэтому при раскрытии возвращаем в неё текущий выбор. Номера
  // раскладываются по рядам тоже только теперь — у закрытой полки нет ширины.
  if (!open && tab.id === 'tabPeaks' && _lastMoments) {
    layoutPins();
    showMomentReadout(selectedMoment());
  }
}

/* Перекрестие по кривой: где бы ни стоял указатель, видно время и уровень
   активности в этой секунде, а не только в отобранных пиках. Именно это и
   отличает график от набора отметок — у него читается вся запись. Ярлык
   сидит у точки на кривой: глазу не нужно бегать к подписи под графиком. */
function handleChartMove(e) {
  const rail = $('momentsRail');
  if (!rail || !e.target.closest || !e.target.closest('#momentsRail')) return;
  // Над номером момента показываем сам момент: он точнее произвольной секунды.
  // Вне рамки (шапка, ось, строка подробностей) перекрестию делать нечего.
  if (!rail.classList.contains('has-curve') || !e.target.closest('#momentsFrame')
      || e.target.closest('.peakpin')) {
    hideChartCursor();
    return;
  }

  const track = $('momentsTrack');
  const box = track && track.getBoundingClientRect();
  if (!box || !box.width) return;
  const ratio = Math.max(0, Math.min(1, (e.clientX - box.left) / box.width));
  const values = _signal.values;
  const value = values[Math.round(ratio * (values.length - 1))];

  const cursor = $('momentsCursor');
  if (cursor) {
    cursor.hidden = false;
    cursor.style.setProperty('--f', ratio.toFixed(4));
    cursor.style.setProperty('--yf', (chartY(value) / 100).toFixed(4));
    // У правого края ярлык уходит влево от линии, иначе его срежет рамка.
    cursor.classList.toggle('is-flip', ratio > 0.78);
  }
  const tr = currentTr();
  const time = $('momentsCursorTime');
  const level = $('momentsCursorLevel');
  if (time) time.textContent = _chartTotal ? clock(ratio * _chartTotal) : '';
  if (level) {
    level.textContent = t(tr, 'peaks_cursor_level', '{n} от пика')
      .replace('{n}', `${Math.round(value * 100)}%`);
  }

  // Указатель ушёл с номера на кривую — подробности возвращаются к выбранному
  // моменту, иначе в строке застрял бы тот, мимо которого просто провели.
  const sel = selectedMoment();
  if (_shownMoment !== sel) showMomentReadout(sel);
}

function hideChartCursor() {
  const cursor = $('momentsCursor');
  if (cursor) cursor.hidden = true;
}

/* Сброс строки — только когда указатель или фокус ушли с графика целиком.
   Переход с номера на соседний сбрасывать нечего: на нём тут же сработает
   наведение, и строка дважды за кадр меняла бы содержимое. */
function handleMomentLeave(e) {
  const rail = $('momentsRail');
  if (!rail) return;
  if (e.type === 'pointerleave' && e.target !== rail) return;
  if (e.type === 'focusout' && e.relatedTarget && rail.contains(e.relatedTarget)) return;
  if (e.type === 'focusout' && !rail.contains(e.target)) return;
  hideChartCursor();
  showMomentReadout(selectedMoment());
}

/* Раньше отметка прокручивала страницу к карточке и подсвечивала её. Теперь
   она открывает клип на сцене: «почему выбран этот момент» и «вот что из него
   вышло» — один вопрос, и разрывать его прокруткой незачем. */
function handleMomentClick(e) {
  if (!e.target.closest) return;
  const step = e.target.closest('.peakchart__step');
  if (step) {
    stepMoment(Number(step.dataset.step));
    return;
  }
  if (e.target.closest('#momentsOpen')) {
    openMomentClip(_shownMoment != null ? _shownMoment : selectedMoment());
    return;
  }
  const btn = e.target.closest('.peakpin');
  if (!btn) return;
  const idx = Number(btn.dataset.moment);
  _pinnedMoment = idx;
  showMomentReadout(idx);
  openMomentClip(idx);
}
const _origUpdateDynamicI18n = window.updateDynamicI18n;
window.updateDynamicI18n = function() {
  if (typeof _origUpdateDynamicI18n === 'function') _origUpdateDynamicI18n();
  // Та же причина, что и выше: списка моментов и окна клипа нет на других
  // страницах, а смену языка они получают вместе со всеми.
  if (!document.getElementById('clipsList')) return;
  if (_lastMoments) renderMoments(_lastMoments);
  // Строка под полосой прогона собрана из словаря со ссылкой внутри.
  if (runNoteShown) setRunNote(runNoteShown.kind, runNoteShown.startedAt);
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
const SUB_KEY = { tiktok_classic:'opt_sub1_n', minimal_pop:'opt_sub2_n', neon_drop:'opt_sub3_n',
                  marker_box:'opt_sub4_n', editorial_serif:'opt_sub5_n', podcast_clean:'opt_sub6_n',
                  beast_mode:'opt_sub7_n', impact_caps:'opt_sub8_n', tiktok_box:'opt_sub9_n' };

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

/* Число готовых клипов в шапке раздела (#clipsCount). Живёт и пока нарезка
   идёт — клипы приходят по одному, и число каждый раз коротко подпрыгивает
   (.is-bump): видно, что работа движется. Пустая строка — числа нет вовсе. */
function setClipsCount(n) {
  const el = $('clipsCount');
  if (!el) return;
  const text = n === null ? '' : String(n);
  if (el.textContent === text) return;
  el.textContent = text;
  el.classList.remove('is-bump');
  if (!text) return;
  void el.offsetWidth;   // перезапуск анимации
  el.classList.add('is-bump');
}

function clearVerdict() {
  if ($('clipsVerdict')) $('clipsVerdict').innerHTML = '';
  setClipsCount(null);
}

/* Факт итога: подпись тише, значение — ярче. Строка фактов — моно, через
   тонкие черты (.vfact в index.css), а не россыпь одинаковых плашек. */
function verdictFact(label, value, warn = false) {
  return `<span class="vfact${warn ? ' vfact--warn' : ''}">` +
         (label ? `<span class="vfact__k">${label}</span>` : '') +
         (value ? `<b>${value}</b>` : '') + '</span>';
}

function renderVerdict(clips, tr, wantVertical) {
  const box = $('clipsVerdict');
  if (!box) return;
  setClipsCount(clips.length);
  // Клипов не осталось (удалили все): про формат и субтитры сказать нечего,
  // а «9:16 не вышло» над пустой колодой было бы неправдой. Ноль — в числе.
  if (!clips.length) {
    box.innerHTML = '';
    return;
  }
  const gotVertical = clips.some(c => c.vertical_url || isNativeVertical(c));
  const withSubs = clips.filter(c => c.subtitle_lines > 0);
  const chips = [];

  chips.push(verdictFact(t(tr, 'js_verdict_fmt', 'Формат'), gotVertical ? '9:16' : '16:9'));

  // Режим кадрирования — фактический, а не запрошенный: auto умеет
  // откатиться на crop, и молчать об этом нечестно.
  // При native кадрировать было нечего, и чип про кадрирование только сбивал бы.
  const mode = (clips.find(c => c.vertical_mode && !isNativeVertical(c)) || {}).vertical_mode;
  if (gotVertical && mode) {
    chips.push(verdictFact(t(tr, 'js_verdict_crop', 'Кадрирование'),
                           esc(t(tr, VERT_KEY[mode] || '', mode))));
  }
  if (wantVertical && !gotVertical) {
    chips.push(verdictFact('', t(tr, 'js_vert_failed', '9:16 не вышло'), true));
  }

  const style = (withSubs.find(c => c.subtitle_style) || {}).subtitle_style;
  const styleName = style ? esc(t(tr, SUB_KEY[style] || '', style)) : '';
  chips.push(withSubs.length
    ? verdictFact(t(tr, 'js_dl_subs', 'Субтитры'), styleName)
    : verdictFact(t(tr, 'js_no_subs', 'Без субтитров'), ''));

  // Язык речи определяется сам (выбора в форме нет) — чип показывает, что
  // определилось, чтобы промах автоопределения было видно сразу.
  const lang = (clips.find(c => c.language) || {}).language;
  if (lang) {
    chips.push(verdictFact(t(tr, 'js_verdict_lang', 'Язык'), esc(String(lang).toUpperCase())));
  }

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
  return [stablePart(c.url), stablePart(c.vertical_url),
          c.clean_url, c.clean_vertical_url, c.vertical_mode,
          c.vertical_confidence, c.vertical_template, c.vertical_reason,
          stablePart(c.subtitle_url), c.subtitle_style, c.subtitle_lines, c.duration_s,
          c.event_time, c.boundary_source, c.chat_rank, c.ml_rank,
          JSON.stringify(c.title_style || null), JSON.stringify(c.color_grade || null),
          c.title || c.clip || '', !!c.restorable].join('|');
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
  const cleanUrl = vert ? c.clean_vertical_url : c.clean_url;
  // #t=0.1 просит браузер отмотать на кадр вглубь, иначе он рисует чёрный
  // прямоугольник вместо первого кадра.
  const main = (vert || wide) + '#t=0.1';
  const missed = wantVertical && !isVertical;

  // Метаданные грузит только герой. Остальные подтягивают первый кадр,
  // когда доедут до экрана (см. observeClipPlayers).
  const preload = hero ? 'metadata' : 'none';

  // Паспорт клипа — одна строка фактов над названием. Раньше они жили в трёх
  // местах: медальон над карточкой, «корона» сверху и тайм-код посреди ручек.
  const facts = [
    `<span>${clock(c.event_time)} <b>${t(tr, 'js_timecode', 'в исходнике')}</b></span>`,
    `<span>${c.duration_s} ${t(tr, 'js_sec', 'с')}</span>`,
  ];
  if (c.subtitle_lines > 0) {
    facts.push(`<span>${c.subtitle_lines} ${t(tr, 'js_lines', 'строк')}</span>`);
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
  const fileIds = c.files || {};
  const freshDownload = (kind, fallback) => fileIds[kind]
    ? `/api/clips/${encodeURIComponent(fileIds[kind])}/download` : fallback;
  const files = [];
  if (vert) files.push(`<a href="${esc(freshDownload('horizontal', wide))}" download>${native ? '9:16' : '16:9'}</a>`);
  if (c.subtitle_url) {
    files.push(`<a href="${esc(freshDownload('subtitle', mediaUrl(c.subtitle_url)))}" download>` +
               `${t(tr, 'js_dl_subs', 'Субтитры')}</a>`);
  }
  const mainDownloadUrl = freshDownload(vert ? 'vertical' : 'horizontal', mainUrl);

  const crown = hero
    ? `<span class="clip__tag clip__crown">${t(tr, 'js_top_moment', 'Сильнейший сигнал зрителей')}</span>` : '';
  const warn = missed
    ? `<span class="clip__tag clip__warn">${t(tr, 'js_vert_failed', '9:16 не вышло')}</span>` : '';
  const subWarn = c.subtitle_warning
    ? `<span class="clip__tag clip__warn" title="${esc(c.subtitle_warning)}">${esc(c.subtitle_warning)}</span>`
    : (c.subtitle_error ? `<span class="clip__tag clip__warn" title="${esc(c.subtitle_error)}">${t(tr, 'js_subs_error', 'Ошибка субтитров')}</span>` : '');
  const versionId = c.clip_version && c.clip_version.version_id;
  // Оценка спрашивает ровно то же, что экран обучения, и теми же словами —
  // список ступеней у них общий (clipGrades.js). Раньше здесь стояли голые
  // «0 1 2 3» без легенды и жаргонный «Инвалид»: понять, чем 2 отличается от
  // 3, можно было только у автора датасета.
  const rateQ = t(tr, 'js_rate_q', 'Насколько хорош этот момент?');
  const rating = versionId ? `
          <div class="clip__rating dev-only" data-candidate="${esc(c.candidate_id)}"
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
  // Профиль заголовка независим от субтитров; у старых клипов его нет — тогда стиль субтитров.
  const styleId = c.title_profile || c.subtitle_style || 'tiktok_classic';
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
    ? `<span class="clip__tag clip__twin">${t(tr, 'js_also_in_' + opts.twin.source,
         opts.twin.source === 'ml' ? 'Также в топе ML' : 'Также в топе чата')} · #${opts.twin.rank}</span>`
    : '';

  const effectiveRunId = c.run_id || CURRENT_RUN_ID || '';
  // Выбранный для клипа трек — до сводки на кнопке «Музыка», которая его
  // показывает.
  restoreMusicPick(domKey, effectiveRunId, c.candidate_id);
  restoreFootageState(domKey, effectiveRunId, c.candidate_id);
  if (c.words) subtitleStateFor(domKey, c, effectiveRunId);
  // Порядок колонки — порядок работы: что это за клип, как он называется,
  // чем его править (вкладки), что к нему приложено. Подвал держит всё, что
  // пишет файл: скачать, вшить в этот клип, вшить во все. Статус прожига стоит
  // там же — предупреждение «файл будет заменён» появляется там, куда нажали.
  // Раньше «Скачать» стояло под тремя раскрывашками и уезжало за край экрана.
  return `<article class="clip clip--${isVertical ? 'v' : 'h'}${hero ? ' clip--hero' : ''}"
      data-clip-key="${esc(domKey)}" data-server-key="${esc(clipServerKey(c))}"
      data-candidate="${esc(c.candidate_id || '')}"
      data-run-id="${esc(effectiveRunId)}"
      data-rank="${i + 1}" data-src-name="${esc(srcName)}"
      data-event-sec="${Math.round(toSeconds(c.event_time))}"
      data-words="${c.words ? '1' : ''}">
      <div class="clip__body">
        <div class="clip__media">
          <div class="clip__preview-box clip__preview-box--${isVertical ? 'v' : 'h'}" data-clip-id="${esc(domKey)}">
            <video class="clip__player clip__player--${isVertical ? 'v' : 'h'}"
                   data-file-id="${esc(fileIdOf(c))}"
                   data-clean-url="${esc(cleanUrl || '')}"
                   data-baked-grade="${bakedGrade}"
                   controls playsinline preload="${preload}" src="${main}"></video>
            <div class="clip__title-overlay" data-style="${esc(styleId)}" aria-hidden="true">
              <span class="clip__title-overlay-text">${esc(titleDisplay)}</span>
            </div>
          </div>
          ${versionStrip(domKey, c, tr)}
        </div>
        <div class="clip__info">
          <header class="clip__head">
            <div class="clip__meta">
              <span class="clip__rank" aria-label="${esc(rankLabel)}">#${i + 1}</span>${
                srcName ? `<span class="clip__rank-src" aria-hidden="true">${esc(srcName)}</span>` : ''}
              <span class="clip__facts">${facts.join('')}</span>
            </div>
            ${crown || twin || warn || subWarn ? `<div class="clip__tags">${crown}${twin}${warn}${subWarn}</div>` : ''}
            <label class="clip__title-label" for="cliptitle-${domKey}">
              ${t(tr, 'js_title_label', 'Название')}
            </label>
            <input type="text" id="cliptitle-${domKey}" class="clip__title-input" maxlength="200"
                   value="${esc(titleVal)}"
                   placeholder="${t(tr, 'js_edit_title_ph', 'Название клипа...')}"
                   data-clip-id="${esc(domKey)}"
                   data-candidate-id="${esc(c.candidate_id || '')}"
                   data-run-id="${esc(effectiveRunId)}"
                   data-url="${wide}"
                   data-orig-url="${wide}"
                   data-vurl="${vert}"
                   data-sub="${mediaUrl(c.subtitle_url)}"
                   data-style="${esc(c.title_profile || c.subtitle_style || '')}">
          </header>
          ${clipTabs(domKey, tr, {
            title: titleStyleControls(domKey, styleId, tr, c.title_style, c.duration_s),
            subs: c.words ? subtitleControls(domKey, tr) : (c.subtitle_warning || c.subtitle_error ? `
              <div class="clip__style is-off">
                <p class="clip__panel-hint is-warn" style="color: #ffaa40; padding: 12px 16px;">
                  ⚠ ${esc(c.subtitle_warning || c.subtitle_error)}
                </p>
              </div>` : null),
            color: colorGradeControls(domKey, tr, initialGrade),
            frame: framingControls(domKey, c, tr),
            music: MUSIC_TRENDS_ENABLED ? musicControls(domKey, c, tr) : '',
            footage: footageControls(domKey, c, tr, isVertical),
          })}
          ${c.description || details || files.length || rating ? `<div class="clip__extra">
            ${c.description ? `<div class="clip__desc">
              <span class="clip__desc-label">${t(tr, 'js_desc_label', 'Описание для публикации')}</span>
              <span class="clip__desc-row">
                <output class="clip__desc-text">${esc(c.description)}</output>
                <button type="button" class="clip__desc-copy" data-text="${esc(c.description)}">
                  ${t(tr, 'js_desc_copy', 'Скопировать')}</button>
              </span>
            </div>` : ''}${details}
            ${files.length ? `<div class="clip__files dev-only">${
              t(tr, 'js_files_more', 'ещё файлы')}: ${files.join('')}</div>` : ''}
            ${rating}
          </div>` : ''}
          <footer class="clip__foot">
            <div class="clip__title-status" aria-live="polite"></div>
            <div class="clip__cta">
              <div class="clip__dl">
                <a class="btn btn--sm clip__download" href="${esc(mainDownloadUrl)}" data-fmt="${mainFmt}"
                   download="${esc(downloadName(titleVal, mainUrl))}">
                  <span class="clip__dl-label">${t(tr, 'js_dl_169', 'Скачать')} ${mainFmt}</span></a>
                <button type="button" class="clip__dl-more" aria-haspopup="menu" aria-expanded="false"
                        aria-label="${esc(t(tr, 'js_dl_more', 'Ещё: вшить без скачивания, исходник'))}"
                        title="${esc(t(tr, 'js_dl_more', 'Ещё: вшить без скачивания, исходник'))}">
                  <svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.5L6 8l3.5-3.5"/></svg>
                </button>
              </div>
              <p class="clip__dl-note" hidden></p>
            </div>
            <button type="button" class="clip__restore${c.restorable ? '' : ' hidden'}" data-clip-id="${esc(domKey)}">
              ${t(tr, 'js_restore_btn', 'Вернуть исходное видео')}
            </button>
          </footer>
        </div>
      </div>
    </article>`;
}

/* Вкладки инспектора. Три инструмента правки не нужны одновременно: цикл
   работы — «подвинул ручку, посмотрел на кадр», и открытая вкладка держит
   ручки рядом с видео, а не ниже на полэкрана прокрутки, как было у трёх
   раскрывашек подряд.

   По умолчанию все три свёрнуты: чаще клип просто смотрят и скачивают, и
   дюжина ручек заголовка на входе — шум. Повторный клик по открытой вкладке
   сворачивает её. Раз выбранной вкладки может не быть, это не шаблон tabs из
   WAI-ARIA (там одна вкладка выбрана всегда), а группа кнопок-раскрывашек с
   aria-expanded; стрелки только переводят фокус между ними. */
const MUSIC_TRENDS_ENABLED = import.meta.env.VITE_MUSIC_TRENDS_ENABLED !== 'false';
const CLIP_TABS = [
  ['title', 'js_tab_title', 'Заголовок'],
  // Есть только у клипов, нарезанных после переноса субтитров (у них есть
  // слова — words.json); у остальных субтитры вшиты при нарезке.
  ['subs', 'js_tab_subs', 'Субтитры'],
  ['color', 'js_tab_color', 'Цвет'],
  ['frame', 'js_tab_frame', 'Кадр 9:16'],
  ...(MUSIC_TRENDS_ENABLED ? [['music', 'js_tab_music', 'Музыка']] : []),
  ['footage', 'js_tab_footage', 'Вставка'],
];

/* Сводка на кнопке вкладки: мини-превью и текущее значение. Три слова со
   стрелкой не говорили, что это настройки и зачем их нажимать; кнопка, на
   которой видно «что меняю» (буквы заголовка, полоска цвета, рамка кадра) и
   «что стоит сейчас», объясняет себя сама — и остаётся честной, когда
   панель свёрнута. Обновляется из тех же мест, что и подписи ручек. */
const NEUTRAL_GRADE = { brightness: 0, contrast: 1, saturation: 1, gamma: 1 };

function rgbaOf(hex, alpha) {
  const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || ''));
  if (!m) return 'transparent';
  const n = parseInt(m[1], 16);
  return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${Math.max(0, Math.min(1, Number(alpha) || 0))})`;
}

function tabSummary(domKey, id, tr) {
  if (id === 'title') {
    const values = titleStyles.get(domKey);
    if (!values) return { value: '', style: '' };
    // Убранный заголовок — чистая кнопка: только значок и имя.
    if (titleOff.has(domKey)) return { value: '', style: '' };
    const stroke = Number(values.outline) > 0 ? '-webkit-text-stroke:1px #000;' : '';
    const plate = values.plate ? `background:${rgbaOf(values.plate_colour, values.plate_alpha)};` : '';
    return {
      value: `${positionLabel(tr, values.position)} · ×${Number(values.size).toFixed(2)}`,
      style: `color:${values.colour};${stroke}${plate}`,
      on: true,
    };
  }
  if (id === 'subs') {
    const st = subtitleStates.get(domKey);
    if (!st) return { value: '', style: '' };
    if (!st.enabled) return { value: '', style: '' };
    return {
      value: `${subStyleName(tr, st.style)} · ${subPositionName(tr, st.position)}`,
      style: `font-family:${SUB_FONT[st.style] || 'inherit'}`,
      on: true,
    };
  }
  if (id === 'color') {
    const values = colorGrades.get(domKey);
    if (!values) return { value: '', style: '' };
    const names = {
      brightness: t(tr, 'js_color_brightness', 'Яркость'),
      contrast: t(tr, 'js_color_contrast', 'Контраст'),
      saturation: t(tr, 'js_color_saturation', 'Насыщенность'),
      gamma: t(tr, 'js_color_gamma', 'Гамма / средние тона'),
    };
    const changed = Object.keys(NEUTRAL_GRADE)
      .filter(name => Math.abs(Number(values[name]) - NEUTRAL_GRADE[name]) > 0.001);
    return {
      value: changed.map(name => names[name]).join(', '),
      style: `filter:${previewFilter(values)}`,
      on: changed.length > 0,
    };
  }
  if (id === 'music') {
    const pick = musicPicks.get(domKey);
    return {
      value: pick ? `${pick.artist} — ${pick.title}` : '',
      style: '',
      on: !!pick,
    };
  }
  if (id === 'footage') {
    const pick = footageState(domKey).pick;
    return { value: footageSummary(pick, tr), style: '', on: !!pick };
  }
  // Кадр 9:16 не включают и не выключают — он есть всегда, поэтому без is-on.
  const mode = framingState(domKey).mode || 'auto';
  const labels = framingModeLabels(tr);
  return {
    value: labels[mode] || t(tr, TEMPLATE_KEY[mode] || '', '') || labels.auto,
    style: '',
  };
}

function syncTabSummary(card, id) {
  const input = card && card.querySelector('.clip__title-input');
  const tab = card && card.querySelector(`.clip__tab[data-tab="${id}"]`);
  if (!input || !tab) return;
  const sum = tabSummary(input.dataset.clipId, id, currentTr());
  const value = tab.querySelector('.clip__tab-val');
  if (value) value.textContent = sum.value;
  const pv = tab.querySelector('.clip__tab-pv');
  if (pv) pv.style.cssText = sum.style || '';
  tab.classList.toggle('is-on', Boolean(sum.on));
  // Крестик есть, только пока функция включена: убрал — кнопка чистая.
  const x = tab.parentElement && tab.parentElement.querySelector('.clip__tab-x');
  if (x) {
    x.hidden = !sum.on;
    tab.classList.toggle('has-x', Boolean(sum.on));
  }
}

/* Крестик «убрать» на кнопке вкладки. Вкладка — сама кнопка, а кнопка в
   кнопке недопустима, поэтому крестик — соседняя кнопка поверх места,
   отведённого во вкладке (clip__tab-xslot). Виден, только пока функция
   включена; убрал — кнопка вкладки остаётся чистой, а вернуть функцию можно
   в её панели, тем же путём, что и включали. */
const TAB_CLEAR = {
  title: ['js_title_off', 'Убрать заголовок из видео'],
  subs: ['js_subs_off', 'Убрать субтитры из видео'],
  color: ['js_color_reset', 'Сбросить цветокор'],
  music: ['js_music_clear', 'Убрать трек'],
  footage: ['js_foot_remove', 'Убрать вставку'],
};

function tabClearButton(id, on, tr) {
  const label = t(tr, TAB_CLEAR[id][0], TAB_CLEAR[id][1]);
  return `<button type="button" class="clip__tab-x" data-tab-clear="${id}"
      aria-label="${esc(label)}" title="${esc(label)}"${on ? '' : ' hidden'}>
      <svg class="clip__tab-x-ico" viewBox="0 0 12 12" aria-hidden="true">
        <path d="M2.5 2.5l7 7M9.5 2.5l-7 7"/></svg>
    </button>`;
}

/* Всё, что зависит от «заголовок убран», у одной карточки: превью, вкладка,
   крестик, панель. Зовётся и при переключении, и после пересборки карточки. */
function syncTitleOff(card, tr = currentTr()) {
  const input = card && card.querySelector('.clip__title-input');
  if (!input) return;
  const key = input.dataset.clipId;
  const off = titleOff.has(key);
  const overlay = card.querySelector('.clip__title-overlay');
  if (overlay) overlay.classList.toggle('is-off', off);
  const style = card.querySelector('.clip__style');
  if (style) {
    style.classList.toggle('is-title-off', off);
    // Ручки ни на что не влияют, пока заголовка нет: fieldset disabled гасит
    // их разом и убирает из обхода клавишей Tab.
    style.querySelectorAll('.clip__group').forEach(group => { group.disabled = off; });
    const note = style.querySelector('.clip__title-offnote');
    if (note) note.hidden = !off;
  }
  syncTabSummary(card, 'title');
}

/* Крестик на кнопке вкладки: убрать функцию из видео. Те же действия, что у
   «Убрать заголовок», выключателя субтитров, «Сбросить цветокор», снятия
   трека и «Убрать вставку» в панелях. Решения, общие у пары карточек одного
   момента (заголовок, субтитры, цвет), применяются к обеим. */
function handleTabClearClick(e) {
  const btn = e.target.closest('[data-tab-clear]');
  if (!btn) return;
  const card = btn.closest('.clip');
  const input = card && card.querySelector('.clip__title-input');
  if (!input) return;
  e.preventDefault();
  const id = btn.dataset.tabClear;
  const tr = currentTr();
  const pair = [card, ...twinCards(card)];
  if (id === 'title') {
    pair.forEach(one => {
      const field = one.querySelector('.clip__title-input');
      if (!field) return;
      titleOff.add(field.dataset.clipId);
      one.dataset.touched = '1';
      syncDownloadCta(one);
      syncTitleOff(one, tr);
    });
  } else if (id === 'subs') {
    const prev = subtitleStates.get(input.dataset.clipId) || normalizeSubState({});
    const next = normalizeSubState({ ...prev, enabled: false });
    pair.forEach(one => {
      storeSubtitleState(one, next);
      one.dataset.touched = '1';
      syncDownloadCta(one);
    });
    applySubtitlePreview(card);
  } else if (id === 'color') {
    const values = colorGrades.get(input.dataset.clipId);
    const fresh = colorDefaults(titleStyleMeta);
    if (!values || !fresh) return;
    Object.assign(values, fresh);
    card.dataset.touched = '1';
    syncDownloadCta(card);
    syncColorControls(card, values);
    applyColorPreview(card);
    syncTwinColor(card, values);
  } else if (id === 'music') {
    if (musicPlay.card === card) stopMusic();
    saveMusicPick(card, null);
    syncMusicPick(card);
  } else if (id === 'footage') {
    footageState(card.dataset.clipKey).pick = null;
    commitFootage(card);
    syncFootagePick(card);
  }
  // Крестик спрятался вместе с функцией — фокус остаётся на её вкладке.
  const tab = card.querySelector(`.clip__tab[data-tab="${id}"]`);
  if (tab && document.activeElement === btn) tab.focus();
}

/* «Вернуть» в панели убранного заголовка — обратное крестику действие. */
function handleTitleReturnClick(e) {
  const btn = e.target.closest('[data-title-return]');
  if (!btn) return;
  const card = btn.closest('.clip');
  if (!card || !card.querySelector('.clip__title-input')) return;
  e.preventDefault();
  const tr = currentTr();
  [card, ...twinCards(card)].forEach(one => {
    const field = one.querySelector('.clip__title-input');
    if (!field) return;
    titleOff.delete(field.dataset.clipId);
    one.dataset.touched = '1';
    syncDownloadCta(one);
    syncTitleOff(one, tr);
  });
  // Вернули заголовок — показываем его сразу, а не только до конца интро.
  applyTitlePreview(card, true);
}

/* Оформление для запроса прожига: убранный заголовок уходит режимом off. */
function titleStyleForBurn(domKey) {
  const style = pickStyle(titleStyles.get(domKey));
  if (!style || !titleOff.has(domKey)) return style;
  return { ...style, mode: 'off' };
}

/* --- Вкладка «Субтитры» (план 2026-10-07, этап 5) -------------------------
   Включить или выключить, стиль, положение. Всё видно сразу поверх клипа
   (applySubtitlePreview), в файл ложится по «Вшить в MP4» вместе с
   заголовком, цветом, музыкой и вставкой. */
const SUB_STYLE_IDS = ['tiktok_classic', 'minimal_pop', 'neon_drop', 'marker_box',
  'hype_bounce', 'editorial_serif', 'podcast_clean', 'beast_mode', 'impact_caps', 'tiktok_box'];
const SUB_POSITIONS = [
  ['auto', 'js_subs_pos_auto', 'Авто'],
  ['bottom', 'js_subs_pos_bottom', 'Внизу'],
  ['middle', 'js_subs_pos_middle', 'По центру'],
  ['top', 'js_subs_pos_top', 'Вверху'],
];
// Тем же файлом шрифта, что уходит в прожиг (@font-face в index.css).
const SUB_FONT = {
  hype_bounce: '"Peakclip Sub Hype"',
  tiktok_classic: '"Peakclip Title"', minimal_pop: '"Peakclip Title"',
  neon_drop: '"Peakclip Title"', marker_box: '"Peakclip Sub Marker"',
  editorial_serif: '"Peakclip Sub Editorial"',
  podcast_clean: '"Peakclip Sub Podcast"', beast_mode: '"Peakclip Sub Beast"',
  impact_caps: '"Peakclip Sub Impact"', tiktok_box: '"Peakclip Sub TikTok"',
};
const SUB_LAST_KEY = 'peakclip:subs:last';

function subStyleName(tr, style) {
  if (style === 'hype_bounce') return t(tr, 'opt_sub_legacy_hype', 'Hype Bounce');
  return t(tr, SUB_KEY[style] || '', style);
}

function subPositionName(tr, position) {
  const row = SUB_POSITIONS.find(([id]) => id === position) || SUB_POSITIONS[0];
  return t(tr, row[1], row[2]);
}

function normalizeSubState(raw) {
  const s = raw && typeof raw === 'object' ? raw : {};
  return {
    enabled: s.enabled !== false,
    style: SUB_STYLE_IDS.includes(s.style) ? s.style : 'tiktok_classic',
    position: SUB_POSITIONS.some(([id]) => id === s.position) ? s.position : 'auto',
  };
}

function lastSubStyle() {
  try {
    const saved = localStorage.getItem(SUB_LAST_KEY);
    return SUB_STYLE_IDS.includes(saved) ? saved : 'tiktok_classic';
  } catch {
    return 'tiktok_classic';
  }
}

/* Что вшито в активную версию: {style, position}, "off" или null (исходник
   после нарезки — в нём ничего не вшито). */
function burnedSubtitles(versions) {
  const active = (versions || []).find(v => v.active);
  return active ? active.subtitles || null : null;
}

function subtitleStorageKey(card) {
  const runId = card && card.dataset.runId;
  const candidate = card && card.dataset.candidate;
  return runId && candidate ? `peakclip:subs:${runId}:${candidate}` : '';
}

/* Состояние вкладки при отрисовке карточки: сохранённое для этого клипа;
   иначе — то, что вшито в активную версию; иначе субтитры включены стилем,
   которым человек пользовался последним (решение 2026-10-07). */
function subtitleStateFor(domKey, c, runId) {
  if (subtitleStates.has(domKey)) return subtitleStates.get(domKey);
  let state = null;
  try {
    const key = runId && c.candidate_id ? `peakclip:subs:${runId}:${c.candidate_id}` : '';
    const saved = key ? localStorage.getItem(key) : null;
    if (saved) state = normalizeSubState(JSON.parse(saved));
  } catch {
    state = null;
  }
  if (!state) {
    const burned = burnedSubtitles(c.versions);
    if (burned === 'off') state = normalizeSubState({ enabled: false, style: lastSubStyle() });
    else if (burned) state = normalizeSubState({ enabled: true, ...burned });
  }
  if (!state) state = normalizeSubState({ enabled: true, style: lastSubStyle(), position: 'auto' });
  subtitleStates.set(domKey, state);
  return state;
}

function subtitleControls(domKey, tr) {
  const st = subtitleStates.get(domKey) || normalizeSubState({});
  const key = esc(domKey);
  return `
    <div class="clip__style clip__subs${st.enabled ? '' : ' is-off'}" data-clip-id="${key}">
      <div class="clip__panel-head">
        <p class="clip__panel-hint">${t(tr, 'js_subs_hint',
          'Видны поверх клипа сразу. В файл ложатся по «Вшить в MP4» вместе с заголовком.')}</p>
      </div>
      <button type="button" class="clip__subs-on" aria-pressed="${st.enabled}">
        <span class="clip__subs-switch" aria-hidden="true"></span>
        <span>${t(tr, 'js_subs_toggle', 'Субтитры в кадре')}</span>
      </button>
      <fieldset class="clip__group clip__subs-group"${st.enabled ? '' : ' disabled'}>
        <legend class="clip__group-name">${t(tr, 'js_subs_style', 'Стиль')}</legend>
        <div class="clip__subs-styles">
          ${SUB_STYLE_IDS.map(style => `<button type="button"
              class="clip__subs-style clip__subs-style--${style}" data-sub-style="${style}"
              aria-pressed="${st.style === style}">
              <span class="clip__subs-sample" style="font-family:${SUB_FONT[style]}" aria-hidden="true">Ab</span>
              <span class="clip__subs-name">${esc(subStyleName(tr, style))}</span>
            </button>`).join('')}
        </div>
      </fieldset>
      <fieldset class="clip__group clip__subs-group"${st.enabled ? '' : ' disabled'}>
        <legend class="clip__group-name">${t(tr, 'js_subs_position', 'Положение')}</legend>
        <div class="clip__subs-positions">
          ${SUB_POSITIONS.map(([id, labelKey, label]) => `<button type="button"
              class="clip__subs-pos" data-sub-pos="${id}" aria-pressed="${st.position === id}">
              ${esc(t(tr, labelKey, label))}</button>`).join('')}
        </div>
      </fieldset>
      <p class="clip__subs-note" hidden></p>
    </div>`;
}

/* Ручки панели — по состоянию (после клика, переключения версии, у пары). */
function syncSubtitlePanel(card) {
  const input = card && card.querySelector('.clip__title-input');
  const panel = card && card.querySelector('.clip__subs');
  if (!input || !panel) return;
  const st = subtitleStates.get(input.dataset.clipId) || normalizeSubState({});
  panel.classList.toggle('is-off', !st.enabled);
  const toggle = panel.querySelector('.clip__subs-on');
  if (toggle) toggle.setAttribute('aria-pressed', String(st.enabled));
  panel.querySelectorAll('.clip__subs-group').forEach(group => { group.disabled = !st.enabled; });
  panel.querySelectorAll('[data-sub-style]').forEach(btn => {
    btn.setAttribute('aria-pressed', String(btn.dataset.subStyle === st.style));
  });
  panel.querySelectorAll('[data-sub-pos]').forEach(btn => {
    btn.setAttribute('aria-pressed', String(btn.dataset.subPos === st.position));
  });
  syncTabSummary(card, 'subs');
}

function storeSubtitleState(card, state) {
  const input = card && card.querySelector('.clip__title-input');
  if (!input) return;
  subtitleStates.set(input.dataset.clipId, state);
  const key = subtitleStorageKey(card);
  try {
    if (key) localStorage.setItem(key, JSON.stringify(state));
  } catch {
    // Хранилище закрыто — выбор живёт до перезагрузки страницы.
  }
  syncSubtitlePanel(card);
}

function handleSubtitleClick(e) {
  const btn = e.target.closest && e.target.closest('.clip__subs-on, [data-sub-style], [data-sub-pos]');
  if (!btn || btn.disabled) return;
  const card = btn.closest('.clip');
  const input = card && card.querySelector('.clip__title-input');
  if (!input) return;
  e.preventDefault();
  const prev = subtitleStates.get(input.dataset.clipId) || normalizeSubState({});
  let next;
  if (btn.classList.contains('clip__subs-on')) next = { ...prev, enabled: !prev.enabled };
  else if (btn.dataset.subStyle) next = { ...prev, enabled: true, style: btn.dataset.subStyle };
  else next = { ...prev, enabled: true, position: btn.dataset.subPos };
  next = normalizeSubState(next);
  [card, ...twinCards(card)].forEach(one => {
    storeSubtitleState(one, next);
    one.dataset.touched = '1';
    syncDownloadCta(one);
  });
  try {
    localStorage.setItem(SUB_LAST_KEY, next.style);
  } catch {
    // не запомнится на следующий клип — не страшно
  }
  applySubtitlePreview(card);
}

/* Блок subtitles запроса прожига. У клипов без слов — ничего: их субтитры
   вшиты при нарезке, и сервер идёт прежним путём. */
function subtitlesForBurn(card) {
  const input = card && card.querySelector('.clip__title-input');
  if (!input || !card.dataset.words) return undefined;
  const st = subtitleStates.get(input.dataset.clipId) || normalizeSubState({});
  return { enabled: st.enabled, style: st.style, position: st.position };
}

/* Одно правило для окна клипа со словами (2026-10-12).

   Окно совпадает с файлом — играет сам файл, и поверх него ничего не
   рисуется: это ровно то, что скачается. Есть невшитые правки — плеер
   переходит на чистый мастер, а заголовок, субтитры и цвет рисуются поверх
   вживую. Раньше наложения ложились на файл с уже вшитым оформлением:
   заголовок двоился, а субтитры другого стиля в сервисе не показывались
   вовсе («появится после прожига») — выбор стиля выглядел поломкой.

   Если в файл ничего не вшито (исходник после нарезки), он сам и есть
   чистая основа — плеер не перезагружается. */
function syncLiveBase(card) {
  const player = card.querySelector('.clip__player');
  const input = card.querySelector('.clip__title-input');
  if (!player || !input || !card.dataset.words || !bakedDecor.has(input.dataset.clipId)) return;
  const live = !!unbakedDecor(card);
  card.classList.toggle('is-live', live);
  card.classList.toggle('is-baked', !live);
  const fileClean = bakedDecor.get(input.dataset.clipId) === JSON.stringify(NO_DECOR);
  const box = card.querySelector('.clip__preview-box');
  const footage = !!(box && box.classList.contains('has-footage'));
  if (live && !fileClean) {
    swapFootageBase(player, true);
    if (player.dataset.footBase) player.dataset.liveBase = '1';
  } else if (player.dataset.liveBase) {
    delete player.dataset.liveBase;
    // Превью вставки держит чистый мастер само — не отнимаем.
    if (!footage) swapFootageBase(player, false);
  }
  applyColorPreview(card);
}

async function applySubtitlePreview(card) {
  if (!card || card.dataset.clipKey !== STAGE_KEY) return;
  const player = card.querySelector('.clip__player');
  const input = card.querySelector('.clip__title-input');
  const note = card.querySelector('.clip__subs-note');
  const tr = currentTr();
  const setNote = (text) => {
    if (!note) return;
    note.textContent = text || '';
    note.hidden = !text;
  };
  if (!player || !input || !card.dataset.words) {
    hideSubtitles();
    return;
  }
  const st = subtitleStates.get(input.dataset.clipId) || normalizeSubState({});
  syncLiveBase(card);
  // Окно совпадает с файлом: субтитры (если они есть) видны в самом файле.
  if (!card.classList.contains('is-live')) {
    hideSubtitles();
    setNote('');
    return;
  }
  const box = card.querySelector('.clip__preview-box');
  const footagePreview = !!box && box.classList.contains('has-footage');
  const fileClean = bakedDecor.get(input.dataset.clipId) === JSON.stringify(NO_DECOR);
  if (!fileClean && !player.dataset.footBase) {
    hideSubtitles();
    setNote(t(tr, 'js_subs_note_burned',
      'Не открылся исходник клипа, поэтому новый вид субтитров виден только после «Вшить и скачать».'));
    return;
  }
  if (!st.enabled) {
    hideSubtitles();
    setNote('');
    return;
  }
  setNote('');
  let clip = input.dataset.url || '';
  try {
    clip = decodeURI(clip);
  } catch {
    // ссылка уже в обычном виде
  }
  const createCanvas = footagePreview ? () => {
    const canvas = document.createElement('canvas');
    canvas.className = 'clip__subtitle-composite';
    canvas.setAttribute('aria-hidden', 'true');
    box.insertBefore(canvas, box.querySelector('.clip__title-overlay'));
    return canvas;
  } : null;
  const subtitleParams = {
    clip, style: st.style, position: st.position,
    target: card.classList.contains('clip--v') ? 'vertical' : 'horizontal',
  };
  const sig = JSON.stringify({ ...subtitleParams, footagePreview });
  if (player.dataset.subsSig === sig && subtitlesOn(player)) return;
  const result = await showSubtitles(player, subtitleParams, createCanvas);
  if (result === 'shown') player.dataset.subsSig = sig;
  else delete player.dataset.subsSig;
  if (result === 'failed') {
    const active = subtitleStates.get(input.dataset.clipId) || normalizeSubState({});
    if (card.dataset.clipKey !== STAGE_KEY || !active.enabled ||
        active.style !== st.style || active.position !== st.position || !box.isConnected) return;
    const fallbackResult = await showSubtitleFallback(
      player, subtitleParams, box,
      failed => setNote(failed ? t(tr, 'js_subs_note_failed',
        'Предпросмотр субтитров не загрузился. В файл они всё равно лягут по «Вшить в MP4».')
        : t(tr, 'js_subs_note_static',
          'Статичный предпросмотр: остановите видео на нужном кадре, чтобы увидеть субтитры.')),
    );
    const stillActive = subtitleStates.get(input.dataset.clipId) || normalizeSubState({});
    if (card.dataset.clipKey !== STAGE_KEY || !stillActive.enabled ||
        stillActive.style !== st.style || stillActive.position !== st.position || !box.isConnected) return;
    if (fallbackResult === 'failed') {
      setNote(t(tr, 'js_subs_note_failed',
        'Предпросмотр субтитров не загрузился. В файл они всё равно лягут по «Вшить в MP4».'));
    }
  } else if (result === 'empty') {
    setNote(t(tr, 'js_subs_note_empty', 'В этом клипе не нашлось речи для субтитров.'));
  }
}

function clipTabs(domKey, tr, panels) {
  // null вместо панели — вкладки у этого клипа нет (субтитры у клипов,
  // нарезанных до их переноса в окно клипа).
  const tabs = CLIP_TABS.filter(([id]) => panels[id] !== null);
  const active = tabs.some(([id]) => id === STAGE_TAB) ? STAGE_TAB : null;
  const key = esc(domKey);
  const empty = `<p class="clip__panel-empty">${t(tr, 'js_panel_unavailable',
    'Настройки не загрузились. Обновите страницу.')}</p>`;
  const glyph = { title: 'Aa', subs: 'ab', color: '', frame: '<i></i>',
                  music: '<i></i><i></i><i></i><i></i>', footage: '<i></i><i></i>' };
  return `
    <p class="clip__tabs-label" id="cliptabs-${key}">${esc(t(tr, 'js_tabs_label', 'Настроить клип'))}</p>
    <div class="clip__tabs" role="group" aria-labelledby="cliptabs-${key}">
      ${tabs.map(([id, labelKey, label]) => {
        const sum = tabSummary(domKey, id, tr);
        const tab = `<button type="button"
          class="clip__tab clip__tab--${id}${sum.on ? ' is-on' : ''}${TAB_CLEAR[id] && sum.on ? ' has-x' : ''}" id="cliptab-${key}-${id}" data-tab="${id}"
          aria-controls="clippanel-${key}-${id}" aria-expanded="${id === active}">
          <span class="clip__tab-pv clip__tab-pv--${id}" style="${esc(sum.style)}" aria-hidden="true">${glyph[id]}</span>
          <span class="clip__tab-txt">
            <span class="clip__tab-name">${esc(t(tr, labelKey, label))}</span>
            <span class="clip__tab-val">${esc(sum.value)}</span>
          </span>
          ${TAB_CLEAR[id] ? '<i class="clip__tab-xslot" aria-hidden="true"></i>' : ''}
          <i class="clip__tab-chev" aria-hidden="true"></i></button>`;
        // Кнопка в кнопке недопустима, поэтому крестик — соседняя кнопка,
        // положенная поверх пустого места во вкладке (clip__tab-xslot).
        return TAB_CLEAR[id]
          ? `<div class="clip__tabcell">${tab}${tabClearButton(id, sum.on, tr)}</div>`
          : tab;
      }).join('')}
    </div>
    ${tabs.map(([id]) => `<div class="clip__panel" role="region" data-tab="${id}"
        id="clippanel-${key}-${id}" aria-labelledby="cliptab-${key}-${id}"${
        id === active ? '' : ' hidden'}>${panels[id] || empty}</div>`).join('')}`;
}

/* tab === null сворачивает все панели. */
function selectClipTab(card, tab) {
  if (!card) return;
  card.querySelectorAll('.clip__tab').forEach(btn => {
    btn.setAttribute('aria-expanded', String(btn.dataset.tab === tab));
  });
  card.querySelectorAll('.clip__panel').forEach(panel => {
    panel.hidden = panel.dataset.tab !== tab;
  });
  // Чарт грузится, только когда «Музыку» открыли: большинство клипов
  // скачивают без неё, и ходить за списком на каждое окно незачем.
  if (tab === 'music') fillMusicList(card);
  // Библиотека вставок — так же, по открытию.
  if (tab === 'footage') fillFootageGrid(card);
}

/* ---------------- Музыка: подсказка трендового трека ----------------
   Трек не вшивается. Популярную музыку площадки узнают по отпечатку и глушат
   видео с ней, если трек вшит без лицензии, — поэтому окно подсказывает трек
   и место под дроп, а добавляет его человек в приложении TikTok или Reels,
   где лицензия есть. План: docs/superpowers/plans/2026-09-29-music-trends.md.

   Список — открытый чарт Deezer или поиск по нему (/api/music/*,
   music_trends.py). Треугольник на обложке — послушать превью трека. У
   выбранного трека свои настройки: громкость музыки, звук клипа и фрагмент
   трека; «Примерить на клипе» играет этот фрагмент поверх клипа с этими
   громкостями — так слышно, как трек ляжет на момент. Те же громкости
   человек потом выставит в приложении, поэтому они подписаны процентами,
   как там. Выбор с настройками запоминается для клипа.

   Фрагмент выбирается из 30-секундного превью Deezer, а на машине, где клипы
   режут для себя (PEAKCLIP_MUSIC_FULL), — из всего трека: сервер находит его
   сам (music_full.py). От какого звука считана секунда начала, помнит
   pick.source, длину этого звука — pick.duration. */
const musicPicks = new Map();          // domKey -> {id, artist, title, tiktok, preview, volume, clipVolume,
                                       //            source, duration, start, length, offset, burn}
const musicTracks = new Map();         // id -> трек из чарта или поиска
const musicSearches = new Map();       // запрос -> Promise ответа
let musicTrends = null;                // Promise ответа /api/music/trends
const MUSIC_FIRST = 10;                // сколько треков чарта видно сразу
const PREVIEW_SECONDS = 30;            // превью Deezer — 30 секунд
const MUSIC_DEFAULTS = { volume: 0.6, clipVolume: 1 };
const musicPlay = { audio: null, mode: null, trackId: null, card: null, player: null,
                    clipVolume: 1, stopAt: 0, retried: false, full: false, raf: 0 };
/* Что этот сервер разрешает сверх подсказки: вшить трек в MP4
   (PEAKCLIP_MUSIC_BURN) и взять полный трек вместо превью
   (PEAKCLIP_MUSIC_FULL) — оба только для личного просмотра, звук без
   лицензии. null — ещё не знаем: узнаём из ответа чарта, который грузится при
   первом открытии «Музыки». */
let musicBurnFlag = null;
let musicFullFlag = null;

function musicBurnAllowed() {
  if (musicBurnFlag !== null) return Promise.resolve(musicBurnFlag);
  return loadMusicTrends().then(data => !!data.burn).catch(() => false);
}

function musicFullAllowed() {
  if (musicFullFlag !== null) return Promise.resolve(musicFullFlag);
  return loadMusicTrends().then(data => !!data.full).catch(() => false);
}

/* Что уходит в прожиг вместе с заголовком: выбранный трек и как его свести.
   null — звук клипа остаётся как есть. */
async function musicForBurn(card) {
  if (!MUSIC_TRENDS_ENABLED) return null;
  const pick = musicPicks.get(card.dataset.clipKey);
  if (!pick || pick.burn === false || !(await musicBurnAllowed())) return null;
  const f = musicFragment(card, pick);
  return { track_id: pick.id, source: pick.source === 'full' ? 'full' : 'preview',
           start: f.start, length: f.length, offset: f.offset,
           volume: Number(pick.volume), clip_volume: Number(pick.clipVolume) };
}
let musicSearchTimer = null;

/* Ключ памяти — прогон и момент: тот же клип, открытый из истории или после
   перезагрузки, находит свой выбор. Собирается из данных клипа (clipCard ещё
   не вставил карточку) и из атрибутов карточки — одинаково. */
function musicStoreKey(runId, candidate, domKey) {
  return `peakclip:music:${runId || ''}:${candidate || domKey}`;
}

/* Выбор переживает перезагрузку и открытие клипа из истории: он нужен ровно
   тогда, когда человек уже выложил клип и ищет звук в приложении. */
function restoreMusicPick(domKey, runId, candidate) {
  if (musicPicks.has(domKey)) return;
  try {
    const saved = JSON.parse(localStorage.getItem(musicStoreKey(runId, candidate, domKey)) || 'null');
    if (saved && saved.artist && saved.title) musicPicks.set(domKey, { ...MUSIC_DEFAULTS, ...saved });
  } catch { /* приватный режим — просто без памяти */ }
}

function saveMusicPick(card, pick) {
  const key = card.dataset.clipKey;
  const store = musicStoreKey(card.dataset.runId, card.dataset.candidate, key);
  if (pick) musicPicks.set(key, pick); else musicPicks.delete(key);
  // Звук, который уйдёт в прожиг, изменился — кнопка «Вшить и скачать» скажет об этом.
  syncDownloadCta(card);
  try {
    if (pick) localStorage.setItem(store, JSON.stringify(pick));
    else localStorage.removeItem(store);
  } catch { /* приватный режим */ }
}

/* Где в клипе пик реакции: с него ставить дроп трека. Момент известен в
   секундах записи, начало клипа — окно рендера из рецепта версии. */
function peakInClip(c) {
  const start = Number((((c && c.clip_version) || {}).render_window || {}).start);
  const at = toSeconds(c && c.event_time) - start;
  if (!Number.isFinite(at) || at < 0 || at > Number(c.duration_s || 0)) return null;
  return at;
}

/* ---- Выбор фрагмента: лента под рамкой ----
   Одна дорожка в масштабе клипа. Рамка клипа и красная черта пика реакции
   стоят на месте, под ними едет лента трека со столбиками громкости: что
   попало в рамку, то и звучит. Громкое место тянут под черту — и дроп ложится
   на момент. «Какой кусок трека» и «где он в клипе» решаются одним движением;
   раньше это были две дорожки с разным масштабом и две ручки на одну цель, а
   на клипе длиной с фрагмент нижняя не двигалась вовсе.

   Кислотная область — где музыка звучит в клипе; ручки по её краям подрезают
   вступление и уход. Полоска сверху — весь трек с окном выбранного куска: у
   трека на три минуты лента в девять раз шире рамки, и полоска переносит в
   другое место трека, не протаскивая ленту целиком.

   Выбор хранится как раньше: start — секунда трека, length — длина, offset —
   секунда клипа, где музыка вступает. Положение ленты — их разность:
   p = offset − start, секунда клипа, на которую приходится начало трека. */
const MIN_FRAGMENT = 3;                // короче трёх секунд трек не «читается»
const LANE_MARGIN = 0.1;               // поля дорожки по бокам от рамки клипа; в index.css те же 10%
const LANE_BAR = 3;                    // шаг столбика на ленте, пикселей
const LANE_TAP = 4;                    // сдвиг меньше — это щелчок, а не перетаскивание
const musicShapes = new Map();         // `${kind}:${id}` -> Promise {kind, id, duration, peaks, title, source}
let laneDrag = null;
let lanePalette = null;

function pct(part) { return `${Math.max(0, Math.min(1, part)) * 100}%`; }
function clampTo(value, low, high) { return Math.min(Math.max(value, low), high); }

function musicLane(card) { return card.querySelector('.clip__music-lane'); }

function laneReady(card) {
  const lane = musicLane(card);
  return !!lane && lane.dataset.state === 'ready';
}

/* Секунды с десятыми: шаг подгонки — 0,1 с, и подпись должна его показывать. */
function clockFine(value) {
  const tenths = Math.max(0, Math.round((+value || 0) * 10));
  const s = Math.floor((tenths % 600) / 10);
  return `${Math.floor(tenths / 600)}:${String(s).padStart(2, '0')}.${tenths % 10}`;
}

/* Длина звука, от которого считан фрагмент. Лента загружена — говорит она;
   иначе — длина, запомненная в выборе: прожиг с вкладки «Заголовок» не должен
   обрезать секунду начала по тридцати секундам превью, пока «Музыку» у этого
   клипа ещё не открывали. */
function trackDuration(card, pick) {
  const lane = musicLane(card);
  if (lane && lane.shape && pick && lane.shape.id === pick.id) return lane.shape.duration;
  return Number(pick && pick.duration) || PREVIEW_SECONDS;
}

function clipDuration(card) {
  const box = card.querySelector('.clip__music');
  return Number(box && box.dataset.duration) || PREVIEW_SECONDS;
}

function clipPeak(card) {
  const raw = card.querySelector('.clip__music').dataset.peak;
  return raw === '' || raw === undefined ? null : Number(raw);
}

/* Место на дорожке для секунды клипа: доля ширины с учётом полей. */
function laneAt(clipTime, clipLen) {
  return LANE_MARGIN + (clipTime / clipLen) * (1 - 2 * LANE_MARGIN);
}

/* Выбор, приведённый к границам: фрагмент не длиннее трека и клипа и не
   короче трёх секунд, начало внутри трека, место — внутри клипа. */
function musicFragment(card, pick) {
  const trackLen = trackDuration(card, pick);
  const clipLen = clipDuration(card);
  const maxLen = Math.max(0.5, Math.min(trackLen, clipLen));
  const minLen = Math.min(MIN_FRAGMENT, maxLen);
  const length = clampTo(Number(pick.length) || maxLen, minLen, maxLen);
  const start = clampTo(Number(pick.start) || 0, 0, Math.max(0, trackLen - length));
  const offset = clampTo(Number(pick.offset) || 0, 0, Math.max(0, clipLen - length));
  const round = v => Math.round(v * 10) / 10;
  return { start: round(start), length: round(length), offset: round(offset),
           trackLen, clipLen, maxLen, minLen };
}

/* С чего начинается жест: где музыка звучит в клипе (a…b), где лежит лента
   (p) и какие края области «приклеены» к концам трека. Приклеенный край едет
   вместе с лентой — так короткое превью целиком двигается по длинному клипу;
   неприклеенный стоит в клипе, и под ним просто меняется кусок трека. */
function slipBase(card, pick) {
  const f = musicFragment(card, pick);
  const a = f.offset, b = f.offset + f.length, near = 0.05;
  return { a, b, p: f.offset - f.start, trackLen: f.trackLen, clipLen: f.clipLen, minLen: f.minLen,
           glueL: f.start <= near && a > near,
           glueR: f.start + f.length >= f.trackLen - near && b < f.clipLen - near };
}

/* Лента на новом месте p. Конец трека, заехавший в рамку, укорачивает
   область — музыка кончается вместе с треком, и это видно; совсем увезти
   ленту нельзя: в рамке остаётся не меньше minLen. */
function slipTo(pick, base, p) {
  const low = base.minLen + (base.glueL ? 0 : base.a) - base.trackLen;
  const high = (base.glueR ? base.clipLen : base.b) - base.minLen;
  p = clampTo(p, low, high);
  const a = base.glueL ? Math.max(0, p) : Math.max(base.a, p);
  const b = base.glueR ? Math.min(base.clipLen, p + base.trackLen) : Math.min(base.b, p + base.trackLen);
  pick.offset = a;
  pick.start = a - p;
  pick.length = b - a;
}

/* Подрезка: край области встаёт на секунду клипа at, лента под ним не едет. */
function trimTo(pick, base, edge, at) {
  let a = base.a, b = base.b;
  if (edge === 'a') a = clampTo(at, Math.max(0, base.p), base.b - base.minLen);
  else b = clampTo(at, base.a + base.minLen, Math.min(base.clipLen, base.p + base.trackLen));
  pick.offset = a;
  pick.start = a - base.p;
  pick.length = b - a;
}

function loadShape(kind, trackId) {
  const key = `${kind}:${trackId}`;
  if (!musicShapes.has(key)) {
    const url = (kind === 'full' ? '/api/music/full/' : '/api/music/peaks/') + encodeURIComponent(trackId);
    musicShapes.set(key, fetchJson(url)
      .then(data => ({ kind, id: trackId, duration: Number(data.duration) || PREVIEW_SECONDS,
                       peaks: (data.peaks || []).map(v => Math.max(0.06, Number(v) || 0)),
                       title: data.title || '', source: data.source || '' }))
      .catch(err => { musicShapes.delete(key); throw err; }));
  }
  return musicShapes.get(key);
}

const MUSIC_SOURCES = { youtube: 'YouTube', soundcloud: 'SoundCloud' };

function setLaneState(card, state, text) {
  const lane = musicLane(card);
  lane.dataset.state = state;
  card.querySelector('.clip__music-tl').classList.toggle('is-loading', state !== 'ready');
  card.querySelector('.clip__music-src').textContent = text;
}

/* Звук для ленты: полный трек, если сервер его даёт, иначе превью. Полный
   трек сервер в первый раз ищет и качает — секунд пять-пятнадцать; всё это
   время дорожка ждёт, а не показывает превью: секунды фрагмента у превью и у
   полного трека разные, и выбранное на превью пришлось бы выбросить.

   Фрагмент рассаживается заново, когда звук не тот, от которого он считан
   (был выбран на превью, а пришёл полный трек, или наоборот), и у нового
   выбора: дроп под пик, музыка на весь клип. */
async function loadLaneAudio(card, pick) {
  const lane = musicLane(card);
  if (!lane || lane.dataset.track === pick.id) return;
  const tr = currentTr();
  lane.dataset.track = pick.id;
  lane.shape = null;
  const wantFull = await musicFullAllowed();
  if (lane.dataset.track !== pick.id) return;
  setLaneState(card, 'loading', wantFull
    ? t(tr, 'js_music_full_loading', 'Загружаю полный трек: обычно это 5–15 секунд…') : '');
  syncLane(card, pick);
  let shape = null;
  if (wantFull) shape = await loadShape('full', pick.id).catch(() => null);
  if (!shape) shape = await loadShape('preview', pick.id).catch(() => null);
  // Пока ждали, выбрали другой трек или сняли выбор.
  const current = musicPicks.get(card.dataset.clipKey);
  if (lane.dataset.track !== pick.id || !current || current.id !== pick.id) return;
  lane.shape = shape;
  const kind = shape ? shape.kind : 'preview';
  const duration = shape ? shape.duration : PREVIEW_SECONDS;
  if (current.source !== kind || current.start === undefined) {
    current.source = kind;
    current.duration = duration;
    seatFragment(card, current);
    saveMusicPick(card, current);
  } else if (current.duration !== duration) {
    current.duration = duration;
    saveMusicPick(card, current);
  }
  let note;
  if (!shape) note = t(tr, 'js_music_shape_missing', 'Форма звука не загрузилась. Фрагмент можно выбрать на слух.');
  else if (kind === 'full') {
    note = t(tr, 'js_music_full_ready', 'Полный трек, {source}: {title}')
      .replace('{source}', MUSIC_SOURCES[shape.source] || shape.source).replace('{title}', shape.title);
  } else {
    note = wantFull
      ? t(tr, 'js_music_full_missing', 'Полный трек не нашёлся. Доступно превью, 30 секунд.')
      : t(tr, 'js_music_preview_only', 'Превью трека, 30 секунд.');
  }
  setLaneState(card, 'ready', note);
  syncLane(card, current);
}

/* Дроп — место, где громкость резче всего выросла и удержалась: средняя за
   две секунды после минус средняя за две секунды до. Секунда трека или null. */
function findDrop(shape, from, to) {
  const peaks = shape.peaks, n = peaks.length, per = n / shape.duration;
  const span = Math.max(2, Math.round(2 * per));
  const sums = [0];
  peaks.forEach(v => sums.push(sums[sums.length - 1] + v));
  let best = -Infinity, at = null;
  const first = Math.max(span, Math.ceil(from * per));
  const last = Math.min(n - span, Math.floor(to * per));
  for (let i = first; i <= last; i++) {
    const rise = sums[i + span] - 2 * sums[i] + sums[i - span];
    if (rise > best) { best = rise; at = i / per; }
  }
  return at;
}

/* Поставить дроп трека под пик реакции (нет пика — на первую треть клипа).
   Сначала ищем дроп там, откуда его можно довезти до пика, не укоротив
   музыку: перед ним должно хватить трека до начала клипа, после — до конца. */
function dropUnderPeak(card, pick) {
  const shape = musicLane(card).shape;
  if (!shape) return;
  const base = slipBase(card, pick);
  const peak = clipPeak(card);
  const anchor = peak === null ? base.clipLen / 3 : peak;
  const spare = base.trackLen - base.clipLen;
  const from = spare >= 0 ? anchor : anchor + spare;
  const to = spare >= 0 ? anchor + spare : anchor;
  let at = findDrop(shape, Math.max(0, from), Math.min(base.trackLen, to));
  if (at === null) at = findDrop(shape, 0, base.trackLen);
  if (at !== null) slipTo(pick, base, anchor - at);
}

/* Новый выбор: музыка на весь клип (или весь трек, если он короче клипа) и
   дроп под пиком. */
function seatFragment(card, pick) {
  pick.start = 0;
  pick.offset = 0;
  pick.length = undefined;
  pick.length = musicFragment(card, pick).length;
  dropUnderPeak(card, pick);
  const f = musicFragment(card, pick);
  pick.start = f.start;
  pick.length = f.length;
  pick.offset = f.offset;
}

function laneColors(lane) {
  if (!lanePalette) {
    const css = getComputedStyle(lane);
    lanePalette = { on: css.getPropertyValue('--acid').trim() || '#d8ff3e',
                    off: css.getPropertyValue('--paper-700').trim() || '#82807a' };
  }
  return lanePalette;
}

/* Холст под размер элемента и плотность экрана; null — элемент не виден. */
function fitCanvas(canvas) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width || !height) return null;
  const ratio = window.devicePixelRatio || 1;
  const w = Math.round(width * ratio), h = Math.round(height * ratio);
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  return { ctx, width, height };
}

/* Громкость на отрезке трека: самый громкий столбик отрезка. Если отрезок
   уже одного столбика (короткий клип, лента растянута) — плавно между
   соседними, иначе лента шла бы лесенкой. Формы нет — ровная полоса. */
function loudnessAt(shape, from, to) {
  if (!shape) return 0.18;
  const peaks = shape.peaks, n = peaks.length;
  const a = (from / shape.duration) * n, b = (to / shape.duration) * n;
  if (b - a <= 1) {
    const mid = clampTo((a + b) / 2 - 0.5, 0, n - 1);
    const i = Math.floor(mid), next = Math.min(n - 1, i + 1);
    return peaks[i] + (peaks[next] - peaks[i]) * (mid - i);
  }
  let top = 0;
  for (let i = Math.max(0, Math.floor(a)); i < Math.min(n, Math.ceil(b)); i++) top = Math.max(top, peaks[i]);
  return top;
}

/* Столбики трека на холсте. left — где на холсте начало трека, pps — пикселей
   на секунду трека. Столбики привязаны к треку, а не к холсту: при сдвиге
   лента едет, а не переливается на месте. Звучащая часть — кислотная. */
function paintBars(canvas, shape, f, left, pps, inset) {
  const fit = fitCanvas(canvas);
  if (!fit) return;
  const { ctx, width, height } = fit;
  const colors = laneColors(canvas);
  const step = LANE_BAR / pps;
  for (let k = Math.max(0, Math.floor(-left / LANE_BAR)); k * step < f.trackLen; k++) {
    const x = Math.round(left + k * LANE_BAR);
    if (x > width) break;
    const at = k * step, mid = at + step / 2;
    const tall = Math.max(2, loudnessAt(shape, at, Math.min(f.trackLen, at + step)) * (height - inset));
    const sounds = mid >= f.start && mid <= f.start + f.length;
    ctx.globalAlpha = sounds ? 1 : 0.42;
    ctx.fillStyle = sounds ? colors.on : colors.off;
    ctx.fillRect(x, (height - tall) / 2, LANE_BAR - 1, tall);
  }
  ctx.globalAlpha = 1;
}

/* Дорожка, полоска и подписи из одного выбора. */
function syncLane(card, pick) {
  const lane = musicLane(card);
  if (!lane) return;
  const f = musicFragment(card, pick);
  const shape = lane.shape && lane.shape.id === pick.id ? lane.shape : null;

  const region = lane.querySelector('.clip__music-region');
  region.style.left = pct(laneAt(f.offset, f.clipLen));
  region.style.width = pct(laneAt(f.offset + f.length, f.clipLen) - laneAt(f.offset, f.clipLen));
  const peak = clipPeak(card);
  const mark = lane.querySelector('.clip__music-peakmark');
  mark.hidden = peak === null;
  if (peak !== null) mark.style.left = pct(laneAt(peak, f.clipLen));
  const drop = card.querySelector('.clip__music-drop');
  if (drop) drop.hidden = peak === null;

  const width = lane.clientWidth;
  if (width) {   // вкладка «Музыка» закрыта — рисовать не на чем, нарисуем при открытии
    const pps = (width * (1 - 2 * LANE_MARGIN)) / f.clipLen;
    paintBars(lane.querySelector('.clip__music-ribbon'), shape, f,
              width * LANE_MARGIN + (f.offset - f.start) * pps, pps, 18);
  }
  const over = card.querySelector('.clip__music-over');
  const win = over.querySelector('.clip__music-overwin');
  win.style.left = pct(f.start / f.trackLen);
  win.style.width = pct(f.length / f.trackLen);
  if (over.clientWidth) paintBars(over.querySelector('canvas'), shape, f, 0, over.clientWidth / f.trackLen, 8);

  const trackLabel = `${clockFine(f.start)}–${clockFine(f.start + f.length)}`;
  const out = name => card.querySelector(`[data-music-out="${name}"]`);
  if (out('start')) out('start').textContent = `${trackLabel} / ${clock(f.trackLen)}`;
  if (out('offset')) out('offset').textContent = `${clockFine(f.offset)}–${clockFine(f.offset + f.length)}`;
  const say = (el, min, max, now, text) => {
    el.setAttribute('aria-valuemin', String(min));
    el.setAttribute('aria-valuemax', String(Math.round(max * 10) / 10));
    el.setAttribute('aria-valuenow', String(now));
    el.setAttribute('aria-valuetext', text);
  };
  say(lane.querySelector('.clip__music-slip'), 0, f.trackLen - f.length, f.start, trackLabel);
  say(lane.querySelector('.clip__music-grip--l'), 0, f.clipLen, f.offset, clockFine(f.offset));
  say(lane.querySelector('.clip__music-grip--r'), 0, f.clipLen,
      Math.round((f.offset + f.length) * 10) / 10, clockFine(f.offset + f.length));
}

/* Записать приведённый выбор. commit — отпустили, нажали клавишу или кнопку:
   тогда выбор сохраняется, а идущее прослушивание перезапускается с новым
   фрагментом. */
function applyFragment(card, pick, commit) {
  const f = musicFragment(card, pick);
  pick.start = f.start;
  pick.length = f.length;
  pick.offset = f.offset;
  syncLane(card, pick);
  if (!commit) return;
  saveMusicPick(card, pick);
  const playing = musicPlay.card === card ? musicPlay.mode : null;
  if (playing === 'try') { stopMusic(); tryOnClip(card); }
  if (playing === 'solo') { stopMusic(); soloFragment(card); }
}

/* Секунда клипа под курсором на дорожке. */
function laneSecond(d, clientX) {
  const inner = d.rect.width * (1 - 2 * LANE_MARGIN);
  return ((clientX - d.rect.left - d.rect.width * LANE_MARGIN) / inner) * d.base.clipLen;
}

function handleLanePointerDown(e) {
  const zone = e.target.closest && e.target.closest('.clip__music-lane, .clip__music-over');
  if (!zone) return;
  const card = zone.closest('.clip');
  const pick = card && musicPicks.get(card.dataset.clipKey);
  if (!pick || !laneReady(card)) return;
  e.preventDefault();
  const base = slipBase(card, pick);
  const rect = zone.getBoundingClientRect();
  const grip = e.target.closest('.clip__music-grip');
  const onOverview = zone.classList.contains('clip__music-over');
  let mode = 'slip';
  if (onOverview) mode = 'over';
  else if (grip) mode = grip.classList.contains('clip__music-grip--l') ? 'trimL' : 'trimR';
  (grip || musicLane(card).querySelector('.clip__music-slip')).focus({ preventScroll: true });
  let grab = 0;
  if (onOverview) {
    // Схватили окно — держим за ту же точку; щёлкнули мимо — окно встаёт
    // серединой под курсор и дальше тянется за ним.
    const start = base.a - base.p, length = base.b - base.a;
    const at = ((e.clientX - rect.left) / rect.width) * base.trackLen;
    grab = at >= start && at <= start + length ? at - start : length / 2;
  }
  laneDrag = { card, zone, rect, mode, base, grab, x0: e.clientX, moved: false };
  zone.classList.add('is-dragging');
  if (zone.setPointerCapture) zone.setPointerCapture(e.pointerId);
  if (onOverview) moveLane(e.clientX);
}

function moveLane(clientX) {
  const d = laneDrag;
  const pick = musicPicks.get(d.card.dataset.clipKey);
  if (!pick) return;
  const b = d.base;
  if (d.mode !== 'over' && !d.moved && Math.abs(clientX - d.x0) < LANE_TAP) return;
  d.moved = true;
  if (d.mode === 'over') {
    // Окно едет по треку, место музыки в клипе стоит — и длина фрагмента тоже.
    const at = ((clientX - d.rect.left) / d.rect.width) * b.trackLen;
    const start = clampTo(at - d.grab, 0, Math.max(0, b.trackLen - (b.b - b.a)));
    slipTo(pick, b, b.a - start);
  } else if (d.mode === 'slip') {
    const pps = (d.rect.width * (1 - 2 * LANE_MARGIN)) / b.clipLen;
    slipTo(pick, b, b.p + (clientX - d.x0) / pps);
  } else {
    trimTo(pick, b, d.mode === 'trimL' ? 'a' : 'b', laneSecond(d, clientX));
  }
  applyFragment(d.card, pick, false);
}

function handleLanePointerMove(e) {
  if (laneDrag) moveLane(e.clientX);
}

function handleLanePointerUp(e) {
  if (!laneDrag) return;
  const d = laneDrag;
  laneDrag = null;
  d.zone.classList.remove('is-dragging');
  const pick = musicPicks.get(d.card.dataset.clipKey);
  if (!pick) return;
  if (!d.moved) {
    // Щелчок по ленте: это место трека встаёт под черту пика. Мимо ленты, по
    // ручке или без пика — ничего не меняется.
    const peak = clipPeak(d.card);
    const at = laneSecond(d, e.clientX);
    const onTrack = at - d.base.p >= 0 && at - d.base.p <= d.base.trackLen;
    if (d.mode !== 'slip' || e.type !== 'pointerup' || peak === null || !onTrack) return;
    slipTo(pick, d.base, d.base.p + peak - at);
  }
  applyFragment(d.card, pick, true);
}

/* Сдвиг ленты на шаг — кнопками и клавишами: замена перетаскиванию для тех,
   кому оно неудобно, и подгонка точнее, чем рукой. */
function nudgeLane(card, step) {
  const pick = musicPicks.get(card.dataset.clipKey);
  if (!pick || !laneReady(card)) return;
  const base = slipBase(card, pick);
  slipTo(pick, base, base.p + step);
  applyFragment(card, pick, true);
}

/* Клавиатура: на ленте стрелки двигают её в свою сторону, на ручке — край
   области. Шаг полсекунды, с Alt — 0,1 с, с Shift — пять секунд. Home и End —
   к началу и к концу трека (на ручке — край до упора). */
function handleLaneKey(e) {
  const target = e.target;
  const grip = target && target.closest && target.closest('.clip__music-grip');
  const slip = !grip && target && target.closest && target.closest('.clip__music-slip');
  if (!grip && !slip) return;
  const card = target.closest('.clip');
  const pick = card && musicPicks.get(card.dataset.clipKey);
  if (!pick || !laneReady(card)) return;
  const dir = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[e.key];
  const end = { Home: -1, End: 1 }[e.key];
  if (!dir && !end) return;
  e.preventDefault();
  const base = slipBase(card, pick);
  const step = (dir || 0) * (e.altKey ? 0.1 : e.shiftKey ? 5 : 0.5);
  if (grip) {
    const left = grip.classList.contains('clip__music-grip--l');
    trimTo(pick, base, left ? 'a' : 'b', end ? end * Infinity : (left ? base.a : base.b) + step);
  } else if (end) {
    slipTo(pick, base, end < 0 ? base.a : base.b - base.trackLen);
  } else {
    slipTo(pick, base, base.p + step);
  }
  applyFragment(card, pick, true);
}

function handleLaneResize() {
  document.querySelectorAll('.clip').forEach(card => {
    const pick = musicPicks.get(card.dataset.clipKey);
    const lane = musicLane(card);
    if (pick && lane && lane.clientWidth) syncLane(card, pick);
  });
}

/* Бегущие черты: на дорожке — где сейчас клип, на полоске — где сейчас трек.
   При примерке клип идёт с разгона до вступления музыки, поэтому черта на
   дорожке — время клипа; при «Слушать фрагмент» клип стоит, и черта идёт по
   ленте вместе со звуком. Обновляется покадрово, пока звучит: timeupdate
   приходит четыре раза в секунду, и черта шла бы рывками. */
function syncLaneHead() {
  const { audio, card, player, mode } = musicPlay;
  if (!card) return;
  const pick = musicPicks.get(card.dataset.clipKey);
  const lane = musicLane(card);
  if (!pick || !lane) return;
  const f = musicFragment(card, pick);
  let clipAt = null, trackAt = null;
  if (mode === 'try' && player) {
    clipAt = player.currentTime;
    if (audio && !audio.paused) trackAt = audio.currentTime;
  } else if (mode === 'solo' && audio) {
    trackAt = audio.currentTime;
    clipAt = f.offset - f.start + trackAt;
  }
  const head = lane.querySelector('.clip__music-head');
  head.hidden = clipAt === null;
  if (clipAt !== null) head.style.left = pct(laneAt(clipAt, f.clipLen));
  const overHead = card.querySelector('.clip__music-over .clip__music-head');
  overHead.hidden = trackAt === null;
  if (trackAt !== null) overHead.style.left = pct(trackAt / f.trackLen);
}

function runLaneHead() {
  cancelAnimationFrame(musicPlay.raf);
  const frame = () => {
    if (musicPlay.mode !== 'try' && musicPlay.mode !== 'solo') return;
    syncLaneHead();
    musicPlay.raf = requestAnimationFrame(frame);
  };
  musicPlay.raf = requestAnimationFrame(frame);
}

const PLAY_ICON = '<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M3 1.5v11l9-5.5z" fill="currentColor"/></svg>';
const PAUSE_ICON = '<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M3 1.5h3v11H3zM8 1.5h3v11H8z" fill="currentColor"/></svg>';
const STEP_LEFT_ICON = '<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M9 2.5 4.5 7 9 11.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
const STEP_RIGHT_ICON = '<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M5 2.5 9.5 7 5 11.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';

function musicControls(domKey, c, tr) {
  const peak = peakInClip(c);
  return `<div class="clip__style clip__music" data-clip-id="${esc(domKey)}"
               data-duration="${Number(c.duration_s) || 0}" data-peak="${peak === null ? '' : peak}">
      <div class="clip__panel-head">
        <p class="clip__panel-hint">${t(tr, 'js_music_hint',
          'Трек добавляется в приложении TikTok или Reels: так клип не заглушат за авторские права. Здесь его можно выбрать и примерить.')}</p>
      </div>
      ${peak === null ? '' : `<p class="clip__music-peak"><b>${clock(peak)}</b>
        <span>${t(tr, 'js_music_peak', 'пик реакции: поставьте на него дроп трека')}</span></p>`}

      <div class="clip__music-pick" hidden>
        <span class="clip__music-pick-label">${t(tr, 'js_music_pick', 'Для этого клипа')}</span>
        <b class="clip__music-pick-name"></b>
        <div class="clip__grid clip__music-set">
          <label class="clip__knob">
            <span>${t(tr, 'js_music_volume', 'Громкость музыки')} <b data-music-out="volume"></b></span>
            <input type="range" data-music="volume" min="0" max="1" step="0.05">
          </label>
          <label class="clip__knob">
            <span>${t(tr, 'js_music_clip_volume', 'Звук клипа')} <b data-music-out="clipVolume"></b></span>
            <input type="range" data-music="clipVolume" min="0" max="1" step="0.05">
          </label>
          <div class="clip__knob clip__knob--wide clip__music-tl is-loading">
            <span>${t(tr, 'js_music_segment', 'Фрагмент трека')}
              <b data-music-out="start"></b></span>
            <div class="clip__music-over" aria-hidden="true">
              <canvas></canvas>
              <i class="clip__music-overwin"></i>
              <i class="clip__music-head" hidden></i>
            </div>
            <span id="musicclip-${esc(domKey)}">${t(tr, 'js_music_in_clip', 'Где звучит в клипе')}
              <b data-music-out="offset"></b></span>
            <div class="clip__music-lane" role="group" aria-labelledby="musicclip-${esc(domKey)}"
                 data-state="loading">
              <div class="clip__music-slip" role="slider" tabindex="0"
                   aria-label="${esc(t(tr, 'js_music_slip', 'Положение трека под клипом'))}">
                <canvas class="clip__music-ribbon" aria-hidden="true"></canvas>
              </div>
              <i class="clip__music-shade clip__music-shade--l" aria-hidden="true"></i>
              <i class="clip__music-shade clip__music-shade--r" aria-hidden="true"></i>
              <i class="clip__music-frame" aria-hidden="true"></i>
              <div class="clip__music-region">
                <i class="clip__music-grip clip__music-grip--l" role="slider" tabindex="0"
                   aria-label="${esc(t(tr, 'js_music_in', 'Где музыка вступает'))}"></i>
                <i class="clip__music-grip clip__music-grip--r" role="slider" tabindex="0"
                   aria-label="${esc(t(tr, 'js_music_out', 'Где музыка уходит'))}"></i>
              </div>
              <i class="clip__music-peakmark" aria-hidden="true"></i>
              <i class="clip__music-head" aria-hidden="true" hidden></i>
            </div>
            <div class="clip__music-tools">
              <button type="button" class="clip__ghost clip__music-drop">
                ${t(tr, 'js_music_drop', 'Дроп под пик')}</button>
              <span class="clip__music-nudge">
                <button type="button" class="clip__ghost clip__music-step" data-step="-0.1"
                        aria-label="${esc(t(tr, 'js_music_nudge_l', 'Сдвинуть трек на 0,1 с влево'))}">${STEP_LEFT_ICON}</button>
                <span aria-hidden="true">${t(tr, 'js_music_nudge', '0,1 с')}</span>
                <button type="button" class="clip__ghost clip__music-step" data-step="0.1"
                        aria-label="${esc(t(tr, 'js_music_nudge_r', 'Сдвинуть трек на 0,1 с вправо'))}">${STEP_RIGHT_ICON}</button>
              </span>
              <button type="button" class="clip__ghost clip__music-solo">${PLAY_ICON}
                <span>${t(tr, 'js_music_solo', 'Слушать фрагмент')}</span></button>
            </div>
            <p class="clip__music-src" aria-live="polite"></p>
            <p class="clip__music-lanehint">${t(tr, 'js_music_lane_hint',
              'Тяните ленту трека под рамкой клипа: что в рамке, то и звучит. Щелчок по громкому месту ставит его под красную черту пика. Ручки по краям подрезают, где музыка вступает и уходит.')}</p>
          </div>
        </div>
        <div class="clip__music-pick-actions">
          <button type="button" class="clip__ghost clip__music-try">${PLAY_ICON}
            <span>${t(tr, 'js_music_try', 'Примерить на клипе')}</span></button>
          <a class="clip__ghost clip__music-tiktok" target="_blank" rel="noopener noreferrer">
            ${t(tr, 'js_music_tiktok', 'Найти в TikTok')}</a>
          <button type="button" class="clip__ghost clip__music-copy">
            ${t(tr, 'js_music_copy', 'Скопировать название')}</button>
        </div>
        <p class="clip__music-app" data-music-out="app"></p>
        <label class="clip__switch clip__music-burn" hidden>
          <input type="checkbox" class="vh" data-music-burn>
          <i aria-hidden="true"></i>
          <span>${t(tr, 'js_music_burn', 'Вшить трек в MP4')}
            <small>${t(tr, 'js_music_burn_note',
              'только для личного просмотра: опубликованный клип площадки заглушат')}</small></span>
        </label>
      </div>

      <label class="clip__music-search">
        <span class="vh">${t(tr, 'js_music_search', 'Найти трек или исполнителя')}</span>
        <input type="search" class="clip__music-q" maxlength="100" autocomplete="off"
               placeholder="${esc(t(tr, 'js_music_search', 'Найти трек или исполнителя'))}">
      </label>
      <p class="clip__music-listhead" aria-live="polite"></p>
      <ol class="clip__music-list">
        <li class="clip__music-note">${t(tr, 'js_music_loading', 'Загружаю чарт…')}</li>
      </ol>
      <p class="clip__music-source"></p>
    </div>`;
}

function fetchJson(url) {
  return fetch(url).then(r => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))));
}

function loadMusicTrends() {
  if (!musicTrends) {
    musicTrends = fetchJson('/api/music/trends')
      .then(data => { musicBurnFlag = !!data.burn; musicFullFlag = !!data.full; return data; })
      .catch(err => { musicTrends = null; throw err; });   // следующая попытка — заново
  }
  return musicTrends;
}

function searchMusic(query) {
  const key = query.toLowerCase();
  if (!musicSearches.has(key)) {
    musicSearches.set(key, fetchJson('/api/music/search?q=' + encodeURIComponent(query))
      .catch(err => { musicSearches.delete(key); throw err; }));
  }
  return musicSearches.get(key);
}

function musicTrackRow(track, picked, tr) {
  const on = picked && picked.id === track.id;
  const playing = musicPlay.mode === 'listen' && musicPlay.trackId === track.id;
  const listen = t(tr, 'js_music_listen', 'Слушать');
  return `<li class="clip__track${on ? ' is-picked' : ''}${playing ? ' is-playing' : ''}" data-track-id="${esc(track.id)}">
      <button type="button" class="clip__track-play" data-track-id="${esc(track.id)}"
              aria-label="${esc(`${listen}: ${track.artist} — ${track.title}`)}"
              ${track.preview ? '' : `disabled title="${esc(t(tr, 'js_music_nopreview', 'без превью'))}"`}>
        ${track.cover ? `<img class="clip__track-cover" src="${esc(track.cover)}" alt="" loading="lazy" width="40" height="40">`
                      : '<span class="clip__track-cover"></span>'}
        <span class="clip__track-playicon">${playing ? PAUSE_ICON : PLAY_ICON}</span>
      </button>
      <span class="clip__track-pos">${track.position || ''}</span>
      <span class="clip__track-txt">
        <b>${esc(track.title)}</b>
        <small>${esc(track.artist)}</small>
      </span>
      <button type="button" class="clip__ghost clip__track-pick" data-track-id="${esc(track.id)}"
              aria-pressed="${on}">
        ${on ? t(tr, 'js_music_chosen', 'Выбран') : t(tr, 'js_music_choose', 'Выбрать')}</button>
    </li>`;
}

async function fillMusicList(card, showAll = false) {
  const list = card.querySelector('.clip__music-list');
  if (!list) return;
  const field = card.querySelector('.clip__music-q');
  const query = field ? field.value.trim() : '';
  const searching = query.length >= 2;
  if (list.dataset.filled === '1' && !showAll && list.dataset.query === query) { syncMusicPick(card); return; }
  const tr = currentTr();
  let data;
  try {
    data = searching ? await searchMusic(query) : await loadMusicTrends();
  } catch {
    list.innerHTML = `<li class="clip__music-note is-error">${searching
      ? t(tr, 'js_music_search_error', 'Поиск сейчас недоступен. Попробуйте позже.')
      : t(tr, 'js_music_error', 'Чарт сейчас недоступен. Попробуйте позже.')}</li>`;
    return;
  }
  // Пока ответ шёл, запрос могли поменять — показывать старый ответ нельзя.
  if ((field ? field.value.trim() : '') !== query) return;
  const tracks = data.tracks || [];
  tracks.forEach(track => musicTracks.set(track.id, track));
  const picked = musicPicks.get(card.dataset.clipKey);
  const visible = showAll || searching ? tracks : tracks.slice(0, MUSIC_FIRST);
  list.innerHTML = tracks.length
    ? visible.map(track => musicTrackRow(track, picked, tr)).join('') +
      (visible.length < tracks.length
        ? `<li class="clip__music-more"><button type="button" class="clip__panel-reset clip__music-all">${
            t(tr, 'js_music_more', 'Показать ещё {n}').replace('{n}', tracks.length - visible.length)}</button></li>`
        : '')
    : `<li class="clip__music-note">${t(tr, 'js_music_nothing', 'Ничего не нашлось. Попробуйте другое название.')}</li>`;
  list.dataset.filled = '1';
  list.dataset.query = query;
  const head = card.querySelector('.clip__music-listhead');
  if (head) {
    head.textContent = searching
      ? t(tr, 'js_music_found', 'Найдено: {n}').replace('{n}', tracks.length)
      : t(tr, 'js_music_chart', 'Сейчас популярно');
  }
  const source = card.querySelector('.clip__music-source');
  if (source) {
    const when = !searching && data.updatedAt ? new Date(data.updatedAt * 1000).toLocaleString() : '';
    source.innerHTML = `${t(tr, 'js_music_source', 'По данным чарта')} <a href="https://www.deezer.com/"
        target="_blank" rel="noopener noreferrer">Deezer</a>${when ? ' · ' + esc(when) : ''}${
        !searching && data.stale ? ' · ' + t(tr, 'js_music_stale', 'данные могли устареть') : ''}`;
  }
  syncMusicPick(card);
}

function percent(value) { return `${Math.round(Number(value) * 100)}%`; }

function syncMusicPick(card) {
  const box = card.querySelector('.clip__music-pick');
  const pick = musicPicks.get(card.dataset.clipKey);
  const tr = currentTr();
  if (box) {
    box.hidden = !pick;
    if (pick) {
      box.querySelector('.clip__music-pick-name').textContent = `${pick.artist} — ${pick.title}`;
      box.querySelector('.clip__music-tiktok').href = pick.tiktok;
      box.querySelectorAll('[data-music]').forEach(input => {
        input.value = String(pick[input.dataset.music]);
      });
      const out = name => box.querySelector(`[data-music-out="${name}"]`);
      out('volume').textContent = percent(pick.volume);
      out('clipVolume').textContent = percent(pick.clipVolume);
      syncLane(card, pick);
      loadLaneAudio(card, pick);
      const burn = box.querySelector('.clip__music-burn');
      if (burn) {
        burn.hidden = musicBurnFlag !== true;
        burn.querySelector('[data-music-burn]').checked = pick.burn !== false;
      }
      out('app').textContent = t(tr, 'js_music_app',
        'В приложении выставьте так же: добавленный звук {music}, исходный {clip}.')
        .replace('{music}', percent(pick.volume)).replace('{clip}', percent(pick.clipVolume));
    } else {
      // Выбор снят: тот же трек, выбранный снова, рассаживается заново.
      const lane = musicLane(card);
      if (lane) { lane.dataset.track = ''; lane.shape = null; }
    }
  }
  card.querySelectorAll('.clip__track').forEach(row => {
    const on = !!pick && row.dataset.trackId === pick.id;
    row.classList.toggle('is-picked', on);
    const btn = row.querySelector('.clip__track-pick');
    if (btn) {
      btn.setAttribute('aria-pressed', String(on));
      btn.textContent = on ? t(tr, 'js_music_chosen', 'Выбран') : t(tr, 'js_music_choose', 'Выбрать');
    }
  });
  syncTabSummary(card, 'music');
}

/* Один плеер на всё окно: слушать один трек, пока примеряешь другой, — шум.
   Любая остановка клипа (пауза, конец, листание, закрытие окна) останавливает
   и трек и возвращает звук клипа — иначе музыка играла бы над пустым экраном. */
function musicAudio() {
  if (!musicPlay.audio) {
    const audio = new Audio();
    audio.preload = 'auto';
    audio.addEventListener('ended', stopMusic);
    audio.addEventListener('timeupdate', () => {
      const fragment = musicPlay.mode === 'try' || musicPlay.mode === 'solo';
      if (fragment && audio.currentTime >= musicPlay.stopAt) { stopMusic(); return; }
      syncLaneHead();
    });
    audio.addEventListener('playing', syncLaneHead);
    audio.addEventListener('error', retryMusicPreview);
    musicPlay.audio = audio;
  }
  return musicPlay.audio;
}

function stopMusic() {
  const { audio, player, card } = musicPlay;
  clearTimeout(musicPlay.enterTimer);
  if (audio) audio.pause();
  if (player) {
    player.volume = musicPlay.clipVolume;
    player.removeEventListener('pause', stopMusic);
    player.removeEventListener('ended', stopMusic);
    player.removeEventListener('timeupdate', syncLaneHead);
  }
  document.querySelectorAll('.clip__track.is-playing').forEach(row => {
    row.classList.remove('is-playing');
    const icon = row.querySelector('.clip__track-playicon');
    if (icon) icon.innerHTML = PLAY_ICON;
  });
  cancelAnimationFrame(musicPlay.raf);
  if (card) {
    card.querySelectorAll('.clip__music-try, .clip__music-solo').forEach(btn => {
      btn.classList.remove('is-active');
      btn.setAttribute('aria-pressed', 'false');
    });
    card.querySelectorAll('.clip__music-head').forEach(head => { head.hidden = true; });
  }
  musicPlay.mode = null;
  musicPlay.trackId = null;
  musicPlay.player = null;
  musicPlay.card = null;
  musicPlay.full = false;
}

/* Подписанная ссылка на превью живёт около суток, а выбор хранится дольше.
   Протухла — один раз просим свежую и продолжаем с того же места. Полный
   трек отдаёт наш сервер, у него ссылка не протухает: там ошибка — просто стоп. */
async function retryMusicPreview() {
  const { audio, trackId } = musicPlay;
  if (!audio || !trackId || musicPlay.retried || musicPlay.full) { stopMusic(); return; }
  musicPlay.retried = true;
  try {
    const fresh = await fetchJson('/api/music/track/' + encodeURIComponent(trackId));
    if (!fresh.preview || musicPlay.trackId !== trackId) return;
    musicTracks.set(fresh.id, fresh);
    musicPicks.forEach(pick => { if (pick.id === fresh.id) pick.preview = fresh.preview; });
    const at = audio.currentTime || 0;
    audio.src = fresh.preview;
    audio.currentTime = at;
    audio.play().catch(stopMusic);
  } catch {
    stopMusic();
  }
}

function listenTrack(card, trackId) {
  const same = musicPlay.mode === 'listen' && musicPlay.trackId === trackId;
  stopMusic();
  const track = musicTracks.get(trackId);
  if (same || !track || !track.preview) return;
  const audio = musicAudio();
  musicPlay.mode = 'listen';
  musicPlay.trackId = trackId;
  musicPlay.card = card;
  musicPlay.retried = false;
  audio.src = track.preview;
  audio.currentTime = 0;
  audio.volume = 1;
  card.querySelectorAll(`.clip__track[data-track-id="${CSS.escape(trackId)}"]`).forEach(row => {
    row.classList.add('is-playing');
    const icon = row.querySelector('.clip__track-playicon');
    if (icon) icon.innerHTML = PAUSE_ICON;
  });
  audio.play().catch(stopMusic);
}

/* Звук, от которого считан фрагмент: полный трек с нашего сервера или превью
   Deezer. Пока лента грузится, играть нечего: секунды ещё не к чему привязать. */
function laneAudioUrl(card, pick) {
  if (!laneReady(card)) return '';
  const shape = musicLane(card).shape;
  if (shape && shape.kind === 'full') return '/api/music/audio/' + encodeURIComponent(pick.id);
  return (musicTracks.get(pick.id) || {}).preview || pick.preview || '';
}

/* Завести плеер на фрагмент выбранного трека. mode — 'try' или 'solo'. */
function cueFragment(card, pick, mode, url, volume) {
  const audio = musicAudio();
  const f = musicFragment(card, pick);
  musicPlay.mode = mode;
  musicPlay.trackId = pick.id;
  musicPlay.card = card;
  musicPlay.retried = false;
  musicPlay.full = pick.source === 'full';
  musicPlay.stopAt = f.start + f.length;
  audio.src = url;
  audio.currentTime = f.start;
  audio.volume = volume;
  const btn = card.querySelector(mode === 'try' ? '.clip__music-try' : '.clip__music-solo');
  if (btn) { btn.classList.add('is-active'); btn.setAttribute('aria-pressed', 'true'); }
  runLaneHead();
  return { audio, f };
}

/* Послушать сам фрагмент, без клипа: так быстрее понять, тот ли кусок трека
   попал в рамку. Громкость — с ползунка «Громкость музыки», и двигать его
   можно прямо во время прослушивания (handleMusicInput). */
function soloFragment(card) {
  const pick = musicPicks.get(card.dataset.clipKey);
  const same = musicPlay.mode === 'solo' && musicPlay.card === card;
  stopMusic();
  if (same || !pick) return;
  const url = laneAudioUrl(card, pick);
  if (!url) return;
  cueFragment(card, pick, 'solo', url, Number(pick.volume)).audio.play().catch(stopMusic);
}

function tryOnClip(card) {
  const pick = musicPicks.get(card.dataset.clipKey);
  const same = musicPlay.mode === 'try' && musicPlay.card === card;
  stopMusic();
  if (same || !pick) return;
  const url = laneAudioUrl(card, pick);
  if (!url) return;
  const { audio, f } = cueFragment(card, pick, 'try', url, Number(pick.volume));
  // Клип начинается за три секунды до вступления музыки: ждать полминуты,
  // пока дойдёт до места, незачем, а совсем без разгона вступление не слышно.
  const lead = Math.min(3, f.offset);
  const player = card.querySelector('.clip__player');
  if (player) {
    musicPlay.player = player;
    musicPlay.clipVolume = player.volume;
    player.volume = Number(pick.clipVolume);
    player.currentTime = f.offset - lead;
    player.addEventListener('pause', stopMusic);
    player.addEventListener('ended', stopMusic);
    player.addEventListener('timeupdate', syncLaneHead);
    player.play().catch(() => {});
  }
  musicPlay.enterTimer = setTimeout(() => {
    if (musicPlay.mode === 'try' && musicPlay.card === card) audio.play().catch(stopMusic);
  }, player ? lead * 1000 : 0);
}

async function handleMusicClick(e) {
  const target = e.target;
  const card = target.closest && target.closest('.clip');
  if (!card || !target.closest('.clip__music')) return;
  if (target.closest('.clip__music-all')) { fillMusicList(card, true); return; }
  if (target.closest('.clip__music-try')) { tryOnClip(card); return; }
  if (target.closest('.clip__music-solo')) { soloFragment(card); return; }
  const step = target.closest('.clip__music-step');
  if (step) { nudgeLane(card, Number(step.dataset.step)); return; }
  if (target.closest('.clip__music-drop')) {
    const pick = musicPicks.get(card.dataset.clipKey);
    if (!pick || !laneReady(card)) return;
    dropUnderPeak(card, pick);
    applyFragment(card, pick, true);
    return;
  }
  const play = target.closest('.clip__track-play');
  if (play) { listenTrack(card, play.dataset.trackId); return; }
  const copy = target.closest('.clip__music-copy');
  if (copy) {
    const pick = musicPicks.get(card.dataset.clipKey);
    if (!pick) return;
    const tr = currentTr();
    try { await navigator.clipboard.writeText(`${pick.artist} — ${pick.title}`); }
    catch { return; }
    copy.textContent = t(tr, 'js_music_copied', 'Скопировано');
    setTimeout(() => { copy.textContent = t(tr, 'js_music_copy', 'Скопировать название'); }, 1600);
    return;
  }
  const pickBtn = target.closest('.clip__track-pick');
  if (!pickBtn) return;
  const track = musicTracks.get(pickBtn.dataset.trackId);
  if (!track) return;
  const current = musicPicks.get(card.dataset.clipKey);
  // Звучал фрагмент прежнего выбора — под другой трек он уже не тот.
  if (musicPlay.card === card && (musicPlay.mode === 'try' || musicPlay.mode === 'solo')) stopMusic();
  if (current && current.id === track.id) {
    saveMusicPick(card, null);
  } else {
    // Новый трек наследует громкости прошлого выбора: человек их уже
    // подобрал под этот клип. Фрагмент — заново: у другого трека он свой, и
    // рассадит его лента, когда загрузит звук (loadLaneAudio).
    const keep = current ? { volume: current.volume, clipVolume: current.clipVolume } : {};
    saveMusicPick(card, { ...MUSIC_DEFAULTS, ...keep, id: track.id, artist: track.artist,
                          title: track.title, tiktok: track.tiktok, preview: track.preview });
  }
  syncMusicPick(card);
}

/* Ползунки громкости выбранного трека и строка поиска. Громкость во время
   примерки и прослушивания фрагмента меняется на слух сразу. Фрагмент
   выбирается лентой (applyFragment). */
function handleMusicInput(e) {
  const target = e.target;
  const card = target.closest && target.closest('.clip');
  if (!card || !target.closest('.clip__music')) return;
  if (target.matches('[data-music-burn]')) {
    const pick = musicPicks.get(card.dataset.clipKey);
    if (!pick) return;
    pick.burn = target.checked;
    saveMusicPick(card, pick);
    syncDownloadCta(card);   // в файл теперь ляжет другой звук
    return;
  }
  if (target.matches('.clip__music-q')) {
    clearTimeout(musicSearchTimer);
    // Ждём паузы в наборе: запрос на каждую букву — лишняя нагрузка на
    // Deezer и мигающий список.
    musicSearchTimer = setTimeout(() => fillMusicList(card), 350);
    return;
  }
  const name = target.dataset && target.dataset.music;
  const pick = name && musicPicks.get(card.dataset.clipKey);
  if (!pick) return;
  pick[name] = Number(target.value);
  saveMusicPick(card, pick);
  syncMusicPick(card);
  // Звучит фрагмент этого клипа — громкость меняется на слух сразу: музыка и
  // при примерке, и при «Слушать фрагмент», звук клипа — только при примерке
  // (при прослушивании клип стоит).
  const playing = musicPlay.card === card ? musicPlay.mode : null;
  if (name === 'volume' && musicPlay.audio && (playing === 'try' || playing === 'solo')) {
    musicPlay.audio.volume = pick.volume;
  }
  if (name === 'clipVolume' && musicPlay.player && playing === 'try') {
    musicPlay.player.volume = pick.clipVolume;
  }
}

/* ---------------- Вставка: залипательное видео под клипом ----------------
   Второе видео (нарезка мыла, GTA, Subway Surfers или своё) встаёт полосой
   под клипом или над ним и держит взгляд, пока идёт речь. Вшивается тем же
   «Вшить в MP4», что заголовок, цвет и музыка, и только в вертикальную версию
   (jobs/rerender.py: footage_graph). Спека:
   docs/superpowers/specs/2026-09-30-footage-insert-design.md.

   Вкладка устроена как «Музыка»: сверху выбранный ролик с ручками, ниже
   библиотека. Ручек четыре: где вставка (снизу или сверху) и какую долю
   кадра занимает, какая полоса клипа остаётся в кадре, с какой секунды ролик
   начинается и слышно ли его.

   Предпросмотр живой: плеер окна сжимается в свою полосу (object-fit: cover,
   как crop при прожиге), рядом играет лёгкая копия ролика и идёт в ногу с
   клипом. Когда такая вставка уже вшита в файл, предпросмотр выключен: плеер
   и так показывает её. Когда вшита другая, под предпросмотр берётся чистый
   мастер вертикали, иначе готовый сплит делился бы надвое ещё раз. */
const footageStates = new Map();       // domKey -> {pick: {...}|null, burned: раскладка в файле|null}
let footageCatalog = null;             // Promise ответа /api/footage
const FOOTAGE_DEFAULTS = { position: 'bottom', share: 0.45, focus: 0.5, start: 0, volume: 0, scale: 1, media_type: 'video' };
const FOOTAGE_CATS = [
  ['all', 'js_foot_cat_all', 'Все'],
  ['games', 'js_foot_cat_games', 'Игры'],
  ['asmr', 'js_foot_cat_asmr', 'Мыло и песок'],
  ['press', 'js_foot_cat_press', 'Пресс'],
  ['challenge', 'js_foot_cat_challenge', 'Челленджи'],
  ['other', 'js_foot_cat_other', 'Другое'],
  ['own', 'js_foot_cat_own', 'Своё'],
];

function footageStoreKey(runId, candidate, domKey) {
  return `peakclip:footage:${runId || ''}:${candidate || domKey}`;
}

function footageState(domKey) {
  if (!footageStates.has(domKey)) footageStates.set(domKey, { pick: null, burned: null });
  return footageStates.get(domKey);
}

/* Выбор переживает перезагрузку и открытие клипа из истории, как трек во
   «Музыке». Вместе с ним хранится, что уже вшито в файл: без этого после
   перезагрузки предпросмотр лёг бы поверх готового сплита. */
function restoreFootageState(domKey, runId, candidate) {
  if (footageStates.has(domKey)) return;
  try {
    const saved = JSON.parse(localStorage.getItem(footageStoreKey(runId, candidate, domKey)) || 'null');
    if (saved && typeof saved === 'object') {
      footageStates.set(domKey, {
        pick: saved.pick && saved.pick.id ? { ...FOOTAGE_DEFAULTS, ...saved.pick } : null,
        burned: typeof saved.burned === 'string' ? saved.burned : null,
      });
    }
  } catch { /* приватный режим — просто без памяти */ }
}

function storeFootage(card) {
  const key = card.dataset.clipKey;
  const state = footageState(key);
  const store = footageStoreKey(card.dataset.runId, card.dataset.candidate, key);
  try {
    if (state.pick || state.burned) localStorage.setItem(store, JSON.stringify(state));
    else localStorage.removeItem(store);
  } catch { /* приватный режим */ }
}

/* Выбор или раскладка изменились: сохранить и обновить главную кнопку —
   в файл теперь ляжет другой кадр. */
function commitFootage(card) {
  storeFootage(card);
  syncDownloadCta(card);
}

/* Раскладка одной строкой: по ней видно, совпадает ли выбор с тем, что уже
   вшито в файл. */
function footageLayoutKey(pick) {
  const scale = Number(pick.scale) || 1;
  // Масштаб 100% в строку не пишется: отметки «вшито», сделанные до появления
  // масштаба, остаются верными.
  return [pick.id, pick.position, Number(pick.share).toFixed(2), Number(pick.focus).toFixed(2),
          Number(pick.start).toFixed(1), Number(pick.volume).toFixed(2)]
    .concat(Math.abs(scale - 1) > 0.001 ? [scale.toFixed(2)] : []).join('|');
}

/* Где должен быть ролик вставки, когда клип на секунде clipTime: ролик идёт
   по кругу с секунды start. */
function footageClock(start, clipTime, duration) {
  const length = Math.max(0.1, Number(duration) || 60);
  return (((Number(start) || 0) + (Number(clipTime) || 0)) % length + length) % length;
}

/* Чистый мастер вертикали лежит рядом с ней под именем *.clean.mp4. У ссылки
   хранилища (подписанной) такого соседа не вывести — тогда пусто. */
function footageCleanUrl(url) {
  const path = String(url || '').split('#')[0].split('?')[0];
  if (!path.startsWith('/files/') || !/\.mp4$/i.test(path) || /\.clean\.mp4$/i.test(path)) return '';
  return path.replace(/\.mp4$/i, '.clean.mp4');
}

/* A failed run in History links here with only its ID. The authenticated
   job endpoint returns the owner's saved form choices; nothing is submitted
   until the user checks them and presses Start again. */
async function restoreRetryRun(jobId) {
  const epoch = accountEpoch;
  try {
    const response = await fetch('/api/jobs/' + encodeURIComponent(jobId));
    if (disposed || epoch !== accountEpoch) return;
    if (response.status === 401) { askToSignIn(); return; }
    if (!response.ok) throw new Error('Retry source unavailable');
    const data = await response.json();
    if (disposed || epoch !== accountEpoch) return;
    const params = data.job?.retry_params;
    if (!['error', 'cancelled', 'done'].includes(data.status)
        || !params?.url || !canRetryPlatform(params.platform)) {
      throw new Error('Retry settings unavailable');
    }
    if (disposed) return;

    $('url').value = params.url;
    setRadio('platform', params.platform);
    document.querySelector(`input[name="platform"][value="${params.platform}"]`)
      ?.dispatchEvent(new Event('change', { bubbles: true }));
    setRadio('mode', params.platform === 'youtube' && params.mode === 'sequential'
      ? 'sequential' : 'highlights');
    document.querySelector('input[name="mode"]:checked')
      ?.dispatchEvent(new Event('change', { bubbles: true }));

    for (const [key, field] of Object.entries({
      top: 'top', candidate_count: 'candidateCount', max_duration: 'maxDuration',
      ignore_start: 'ignoreStart', ignore_end: 'ignoreEnd',
      delay_compensation: 'delay',
    })) {
      if (Number.isFinite(Number(params[key])) && params[key] !== null && params[key] !== undefined) {
        $(field).value = String(params[key]);
      }
    }
    const method = params.reranker === 'local_ml' ? 'local_ml_only' : params.reranker;
    if (method) setRadio('method', method);
    $('dualCut').checked = params.reranker === 'local_ml' && DEV_MODE;
    if (params.resolution) setRadio('resolution', params.resolution);
    if (typeof params.refine === 'boolean') setRadio('cutQuality', params.refine ? 'deep' : 'standard');
    if (params.vertical) setRadio('vertical', params.vertical);
    if (typeof params.dynamic_duration === 'boolean') {
      $('dynamicDuration').checked = params.dynamic_duration;
      $('dynamicDuration').dispatchEvent(new Event('change', { bubbles: true }));
    }
    if (typeof params.source_credit === 'boolean') {
      $('sourceCredit').checked = params.source_credit;
      $('sourceCredit').dispatchEvent(new Event('change', { bubbles: true }));
    }
    if (params.audio_language) retryAudioLanguage = params.audio_language;
    setSeqStart(params.seq_start || 0);
    ['qualityGroup', 'formatGroup', 'subsGroup'].forEach(id => $(id).classList.remove('hidden'));
    syncMethod();
    renderStudio();
    const candidateCount = Number(params.candidate_count);
    const [minPool, maxPool] = poolBounds(rerankerValue(), Number($('top').value));
    if (Number.isInteger(candidateCount) && candidateCount >= minPool && candidateCount <= maxPool) {
      $('candidateCount').value = String(candidateCount);
    }
    clearStartError();
    forgetRun(jobId);
    const address = new URL(window.location.href);
    address.searchParams.delete('retryRun');
    window.history.replaceState(window.history.state, '', address.pathname + address.search + address.hash);
    showClipToast(tk('hist_retry_ready',
      'Настройки восстановлены. Проверьте их и нажмите «Запустить».'));
  } catch {
    if (!disposed && epoch === accountEpoch) showStartError(tk('hist_retry_unavailable',
      'Не удалось восстановить настройки. Откройте историю и попробуйте ещё раз.'));
  }
}

async function resumeWithRetry() {
  const retryId = new URLSearchParams(window.location.search).get('retryRun');
  if (!retryId) return resumeActiveJob();
  if (retryRestorePending) return false;
  retryRestorePending = true;
  const epoch = accountEpoch;
  try {
    const active = await resumeActiveJob();
    if (!active && !disposed && epoch === accountEpoch) await restoreRetryRun(retryId);
    return active;
  } finally {
    retryRestorePending = false;
    // An account change can call resumeWithRetry while this account's restore
    // is still pending. That call is intentionally coalesced above, so replay
    // it for the now-current account once the old request has released the
    // guard.
    if (!disposed && epoch !== accountEpoch && activeAccountEmail) resumeWithRetry();
  }
}

/* Чистый мастер того, что играет плеер карточки. Локально — сосед файла;
   в сервисе мастер лежит на диске сервера, а не в хранилище, и его отдаёт
   GET /api/clips/source (тот же, что «Скачать исходник»; отвечает и на
   Range, так что плеер перематывает). Версия в адресе — чтобы после смены
   кадра браузер не показал мастер прежней версии из кэша. */
function cleanSourceUrl(card, player) {
  const local = footageCleanUrl(player.getAttribute('src') || '');
  if (local) return local;
  const input = card && card.querySelector('.clip__title-input');
  if (!input) return '';
  const vertical = card.classList.contains('clip--v') && isValidClipUrl(input.dataset.vurl);
  let clip = vertical ? input.dataset.vurl : input.dataset.url;
  if (!isValidClipUrl(clip)) return '';
  try {
    clip = decodeURI(clip);
  } catch {
    // ссылка уже в обычном виде
  }
  const history = clipVersions.get(input.dataset.clipId);
  return '/api/clips/source?' + new URLSearchParams({
    clip, target: vertical ? 'vertical' : 'horizontal', v: (history && history.active) || '',
  }).toString();
}

function cleanUrlFor(player) {
  return player.dataset.cleanUrl || cleanSourceUrl(player.closest('.clip'), player);
}

function footagePositionLabel(tr, position) {
  return position === 'top' ? t(tr, 'js_foot_top', 'Сверху') : t(tr, 'js_foot_bottom', 'Снизу');
}

function footageSummary(pick, tr) {
  if (!pick) return '';   // без вставки кнопка вкладки чистая
  return `${pick.title} · ${footagePositionLabel(tr, pick.position).toLowerCase()} ${Math.round(pick.share * 100)}%`;
}

/* Что уходит в прожиг: выбранный ролик и раскладка. null — кадр как есть.
   Вставка ложится только на вертикальную версию. */
function footageForBurn(card) {
  const pick = footageState(card.dataset.clipKey).pick;
  if (!pick || !card.classList.contains('clip--v')) return null;
  return { id: pick.id, position: pick.position === 'top' ? 'top' : 'bottom',
           share: Number(pick.share), focus: Number(pick.focus),
           start: Number(pick.start) || 0, volume: Number(pick.volume) || 0,
           scale: Number(pick.scale) || 1 };
}

function footageControls(domKey, c, tr, isVertical) {
  const key = esc(domKey);
  const knob = (name, labelKey, label, min, max, step) => `
          <label class="clip__knob">
            <span>${t(tr, labelKey, label)} <b data-foot-out="${name}"></b></span>
            <input type="range" data-foot="${name}" min="${min}" max="${max}" step="${step}">
          </label>`;
  if (!isVertical) {
    return `<div class="clip__style clip__footpanel" data-clip-id="${key}" data-vertical="0">
      <p class="clip__panel-empty">${t(tr, 'js_foot_no_vertical',
        'У этого клипа нет вертикальной версии 9:16, а вставка ложится только на неё. Сделайте её во вкладке «Кадр 9:16».')}</p>
    </div>`;
  }
  return `<div class="clip__style clip__footpanel" data-clip-id="${key}" data-vertical="1" data-cat="all">
      <div class="clip__panel-head">
        <p class="clip__panel-hint">${t(tr, 'js_foot_hint',
          'Второе видео или фото под клипом или над ним: держит взгляд, пока идёт речь. Попадёт в вертикальную версию после «Вшить в MP4».')}</p>
      </div>

      <div class="clip__foot-pick" hidden>
        <div class="clip__foot-pick-head">
          <img class="clip__foot-pick-thumb" alt="" width="54" height="72">
          <div class="clip__foot-pick-title">
            <span class="clip__foot-pick-label">${t(tr, 'js_foot_pick', 'Вставка для этого клипа')}</span>
            <b class="clip__foot-pick-name"></b>
            <div class="clip__foot-pos" role="group" aria-label="${esc(t(tr, 'js_foot_position', 'Расположение'))}">
              ${['bottom', 'top'].map(position => `<button type="button"
                class="clip__foot-posbtn" data-position="${position}" aria-pressed="false">
                <i class="clip__foot-posglyph clip__foot-posglyph--${position}" aria-hidden="true"></i>
                ${footagePositionLabel(tr, position)}</button>`).join('')}
            </div>
          </div>
        </div>
        <div class="clip__grid clip__foot-set">
          ${knob('share', 'js_foot_share', 'Доля кадра', 0.3, 0.6, 0.01)}
          ${knob('scale', 'js_foot_scale', 'Масштаб вставки', 0.5, 2, 0.05)}
          ${knob('focus', 'js_foot_focus', 'Кадр клипа', 0, 1, 0.01)}
          ${knob('start', 'js_foot_start', 'Начало вставки', 0, 59, 0.5)}
          ${knob('volume', 'js_foot_volume', 'Звук вставки', 0, 1, 0.05)}
        </div>
        <div class="clip__foot-pick-actions">
          <button type="button" class="clip__ghost clip__foot-remove">
            ${t(tr, 'js_foot_remove', 'Убрать вставку')}</button>
          <p class="clip__foot-status" aria-live="polite"></p>
        </div>
        <p class="clip__foot-subnote">${t(tr, 'js_foot_nosubs',
          'В предпросмотре кадр собран из чистого видео, без субтитров: при прожиге они лягут поверх готового кадра.')}</p>
      </div>
      <p class="clip__foot-state" aria-live="polite"></p>

      <div class="clip__foot-chips" role="group" aria-label="${esc(t(tr, 'js_foot_cats', 'Раздел библиотеки'))}"></div>
      <details class="disclosure clip__foot-add" hidden>
        <summary>${t(tr, 'js_foot_add', 'Добавить своё видео или фото')}</summary>
        <div class="clip__foot-addbody">
          <div class="clip__foot-addrow">
            <input type="file" class="vh clip__foot-file" id="footfile-${key}"
                   accept="video/mp4,video/quicktime,video/webm,video/x-matroska,image/jpeg,image/png,image/webp,.mp4,.mov,.webm,.mkv,.m4v,.jpg,.jpeg,.png,.webp">
            <label class="clip__ghost clip__foot-filebtn" for="footfile-${key}">
              ${t(tr, 'js_foot_file', 'Выбрать файл')}</label>
            <span class="clip__foot-filehint"></span>
          </div>
          <div class="clip__foot-addrow clip__foot-linkrow" hidden>
            <label class="vh" for="footurl-${key}">${t(tr, 'js_foot_url', 'Ссылка на YouTube')}</label>
            <input type="url" class="clip__music-q clip__foot-url" id="footurl-${key}" maxlength="500"
                   autocomplete="off" placeholder="${esc(t(tr, 'js_foot_url', 'Ссылка на YouTube'))}">
            <button type="button" class="clip__ghost clip__foot-linkbtn">
              ${t(tr, 'js_foot_link', 'Добавить по ссылке')}</button>
          </div>
          <p class="clip__foot-addstatus" aria-live="polite"></p>
        </div>
      </details>
      <ul class="clip__foot-grid">
        <li class="clip__foot-note">${t(tr, 'js_foot_loading', 'Загружаю библиотеку…')}</li>
      </ul>
    </div>`;
}

function loadFootageCatalog(fresh) {
  if (fresh || !footageCatalog) {
    footageCatalog = fetchJson('/api/footage')
      .catch(err => { footageCatalog = null; throw err; });   // следующая попытка — заново
  }
  return footageCatalog;
}

function footageThumb(id) { return `/api/footage/${encodeURIComponent(id)}/thumb`; }

function footageTile(item, tr) {
  const own = item.kind === 'own';
  return `<li class="clip__foot-tile" data-foot-id="${esc(item.id)}">
      <button type="button" class="clip__foot-tilebtn" data-foot-id="${esc(item.id)}" aria-pressed="false">
        <span class="clip__foot-tilemedia"><img src="${footageThumb(item.id)}" alt="" loading="lazy"></span>
        <span class="clip__foot-tilename">${esc(item.title)}</span>
      </button>
      ${own ? `<button type="button" class="clip__foot-del" data-foot-id="${esc(item.id)}"
                aria-label="${esc(t(tr, 'js_foot_delete', 'Удалить'))}: ${esc(item.title)}">
                ${t(tr, 'js_foot_delete', 'Удалить')}</button>` : ''}
    </li>`;
}

/* Библиотека: чипы разделов и сетка обложек. Чипы — фильтр, а не вкладки:
   «Все» показывает всё сразу, и плитка «Своё видео» в конце ведёт туда, где
   лежит раскрывашка с загрузкой. */
async function fillFootageGrid(card) {
  const panel = card.querySelector('.clip__footpanel');
  if (!panel || panel.dataset.vertical !== '1') return;
  const tr = currentTr();
  const grid = panel.querySelector('.clip__foot-grid');
  let data;
  try {
    data = await loadFootageCatalog();
  } catch {
    grid.innerHTML = `<li class="clip__foot-note is-error">${t(tr, 'js_foot_error',
      'Библиотека сейчас недоступна. Попробуйте позже.')}</li>`;
    return;
  }
  const items = data.items || [];
  const cat = panel.dataset.cat || 'all';
  const present = new Set(items.map(item => item.category));
  panel.querySelector('.clip__foot-chips').innerHTML = FOOTAGE_CATS
    .filter(([id]) => id === 'all' || id === 'own' || present.has(id))
    .map(([id, key, label]) => `<button type="button" class="clip__foot-chip${id === cat ? ' is-active' : ''}"
        data-cat="${id}" aria-pressed="${id === cat}">${t(tr, key, label)}</button>`).join('');

  panel.dataset.uploadMb = String(data.upload_mb || 500);
  panel.querySelector('.clip__foot-add').hidden = cat !== 'own';
  panel.querySelector('.clip__foot-linkrow').hidden = !data.links;
  panel.querySelector('.clip__foot-filehint').textContent = t(tr, 'js_foot_file_hint',
    'Видео или фото (mp4, mov, webm, jpg, png, webp) до {n} МБ; до {m} своих файлов. Из длинного видео берутся первые три минуты. Свои файлы удаляются через {d} суток.')
    .replace('{n}', panel.dataset.uploadMb)
    .replace('{m}', String(data.own_limit || 30))
    .replace('{d}', String(data.own_retention_days || 10));

  const shown = items.filter(item => cat === 'all' || item.category === cat);
  const plus = cat === 'all' ? `<li class="clip__foot-tile"><button type="button"
      class="clip__foot-tilebtn clip__foot-plus"><span class="clip__foot-plusmark" aria-hidden="true">+</span>
      <span class="clip__foot-tilename">${t(tr, 'js_foot_plus', 'Своё видео или фото')}</span></button></li>` : '';
  grid.innerHTML = shown.length || plus
    ? shown.map(item => footageTile(item, tr)).join('') + plus
    : `<li class="clip__foot-note">${t(tr, 'js_foot_empty', 'Здесь пока пусто. Добавьте своё видео.')}</li>`;
  if (cat === 'own' && !shown.length) panel.querySelector('.clip__foot-add').open = true;
  syncFootagePick(card);
}

/* Блок выбранного ролика, отметки на плитках, сводка на кнопке вкладки и
   предпросмотр — из одного состояния. */
function syncFootagePick(card) {
  const panel = card.querySelector('.clip__footpanel');
  if (!panel) return;
  const tr = currentTr();
  const state = footageState(card.dataset.clipKey);
  const pick = state.pick;
  const box = panel.querySelector('.clip__foot-pick');
  if (box) {
    box.hidden = !pick;
    if (pick) {
      box.querySelector('.clip__foot-pick-name').textContent = pick.title;
      const thumb = box.querySelector('.clip__foot-pick-thumb');
      if (thumb.dataset.footId !== pick.id) { thumb.dataset.footId = pick.id; thumb.src = footageThumb(pick.id); }
      box.querySelectorAll('.clip__foot-posbtn').forEach(btn => {
        const on = btn.dataset.position === pick.position;
        btn.classList.toggle('is-active', on);
        btn.setAttribute('aria-pressed', String(on));
      });
      const isImage = pick.media_type === 'image';
      const start = box.querySelector('[data-foot="start"]');
      start.disabled = isImage;
      start.max = String(Math.max(0, Math.floor((Number(pick.duration) || 60) - 1)));
      const volume = box.querySelector('[data-foot="volume"]');
      volume.disabled = pick.hasAudio === false || isImage;
      box.querySelectorAll('[data-foot]').forEach(input => { input.value = String(pick[input.dataset.foot]); });
      const out = name => box.querySelector(`[data-foot-out="${name}"]`);
      out('share').textContent = percent(pick.share);
      out('scale').textContent = percent(Number(pick.scale) || 1);
      out('focus').textContent = pick.focus <= 0.02 ? t(tr, 'js_foot_focus_top', 'верх')
        : pick.focus >= 0.98 ? t(tr, 'js_foot_focus_low', 'низ')
        : Math.abs(pick.focus - 0.5) <= 0.02 ? t(tr, 'js_foot_focus_mid', 'центр') : percent(pick.focus);
      out('start').textContent = isImage ? '—' : clock(pick.start);
      out('volume').textContent = (pick.hasAudio === false || isImage) ? t(tr, 'js_foot_noaudio', 'нет звука')
        : pick.volume > 0 ? percent(pick.volume) : t(tr, 'js_foot_muted', 'выкл');
    }
  }
  const note = panel.querySelector('.clip__foot-state');
  if (note) {
    note.textContent = pick && state.burned === footageLayoutKey(pick)
      ? t(tr, 'js_foot_burned_same', 'Эта вставка уже вшита в файл.')
      : !pick && state.burned
        ? t(tr, 'js_foot_burned_gone', 'Вставка убрана, но в файле она ещё есть. Нажмите «Вшить в MP4», чтобы убрать её из видео.')
        : '';
  }
  panel.querySelectorAll('.clip__foot-tile[data-foot-id]').forEach(tile => {
    const on = !!pick && tile.dataset.footId === pick.id;
    tile.classList.toggle('is-picked', on);
    tile.querySelector('.clip__foot-tilebtn').setAttribute('aria-pressed', String(on));
  });
  syncTabSummary(card, 'footage');
  applyFootagePreview(card);
}

/* ---- Предпросмотр вставки: кадр собирается на холсте ----
   Первая версия сжимала сам плеер в его полосу (object-fit) и ставила ролик
   рядом. Выглядело это как два видео в одной рамке: кнопки плеера жили только
   в полосе клипа, а в полосу попадал готовый файл — с уже вшитым заголовком и
   субтитрами, которые после сдвига полосы оказывались не там, где их рисует
   превью заголовка поверх. Получались два заголовка и куски текста в
   случайных местах.

   Теперь кадр собирает холст тем же способом, что ffmpeg при прожиге
   (jobs/rerender.py, footage_graph): из вертикали вырезается полоса во всю
   ширину (focus — какая), ролик заполняет свою часть с обрезкой по центру,
   цветокор — только клипу. Источник клипа — чистый мастер вертикали, без
   вшитого текста, как и при прожиге; заголовок рисует то же превью поверх,
   что и без вставки. Плеер остаётся на своём месте и своего размера (по нему
   меряется рамка и кегль заголовка), но его закрывает холст, а управление —
   одна полоса на весь кадр: пуск, время, перемотка, звук. */
const footageComposites = new Set();   // карточки, у которых сейчас играет собранный кадр
let footageRaf = 0;
const VOLUME_ON_ICON = '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 6h3l4-3v10L5 10H2z" fill="currentColor"/><path d="M11 5.5a3.5 3.5 0 0 1 0 5M12.8 3.5a6 6 0 0 1 0 9" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>';
const VOLUME_OFF_ICON = '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 6h3l4-3v10L5 10H2z" fill="currentColor"/><path d="M11 6l4 4M15 6l-4 4" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>';

/* Раскладка холста W x H: где полоса клипа и где ролик. */
function footageGeometry(width, height, pick) {
  const footH = height * (Number(pick.share) || 0.45);
  const clipH = height - footH;
  const bottom = pick.position !== 'top';
  return { clipY: bottom ? 0 : footH, clipH, footY: bottom ? clipH : 0, footH };
}

/* Какую часть кадра клипа (vw x vh) показать в полосе width x bandH: во всю
   ширину, высота — сколько влезает, сдвиг по высоте — focus. Как crop в ffmpeg. */
function footageBand(vw, vh, width, bandH, focus) {
  const sh = Math.min(vh, (bandH * vw) / Math.max(1, width));
  return { sx: 0, sy: (vh - sh) * Math.min(1, Math.max(0, Number(focus) || 0)), sw: vw, sh };
}

/* Ролик w x h «с заполнением» в окно width x height, обрезка по центру. Как
   scale=…:force_original_aspect_ratio=increase,crop в ffmpeg. */
function footageCover(w, h, width, height) {
  const scale = Math.max(width / w, height / h);
  const sw = width / scale, sh = height / scale;
  return { sx: (w - sw) / 2, sy: (h - sh) / 2, sw, sh };
}

/* Ролик w x h в окне width x height с масштабом zoom, по центру.

   zoom 1 — «с заполнением» (как без масштаба); больше 1 — крупнее, края
   уходят за окно поровну. Меньше 1 — ролик мельче окна и виден целиком или
   почти: по краям остаётся место, его заполняет размытая копия того же ролика
   (fill), как размытые поля у вертикали. Где на холсте рисуется сам ролик —
   dest; он может выходить за окно, лишнее срезает рамка окна. Та же
   арифметика — в jobs/rerender.py (footage_graph). */
function footagePlacement(w, h, width, height, zoom) {
  const scale = Math.max(width / w, height / h) * (Number(zoom) || 1);
  const dw = w * scale, dh = h * scale;
  return { dx: (width - dw) / 2, dy: (height - dh) / 2, dw, dh,
           fill: dw < width - 0.5 || dh < height - 0.5 };
}

function compositeParts(card) {
  const box = card.querySelector('.clip__preview-box');
  return {
    box,
    player: card.querySelector('.clip__player'),
    canvas: box && box.querySelector('.clip__composite'),
    video: box && box.querySelector('.clip__footage'),
    bar: box && box.querySelector('.clip__compbar'),
  };
}

function compBarMarkup(tr) {
  return `
    <button type="button" class="clip__compbtn clip__compplay" aria-label="${esc(t(tr, 'js_foot_play', 'Смотреть'))}">${PLAY_ICON}</button>
    <span class="clip__comptime">0:00 / 0:00</span>
    <input type="range" class="clip__compseek" min="0" max="1000" step="1" value="0"
           aria-label="${esc(t(tr, 'js_foot_seek', 'Перемотка'))}">
    <button type="button" class="clip__compbtn clip__compmute" aria-pressed="false"
            aria-label="${esc(t(tr, 'js_foot_mute', 'Без звука'))}">${VOLUME_ON_ICON}</button>`;
}

/* Холст, ролик под ним и полоса управления — один раз на карточку. */
function ensureComposite(card) {
  const { box } = compositeParts(card);
  const key = card.dataset.clipKey;
  let video = box.querySelector('.clip__footage');
  if (!video) {
    video = document.createElement('video');
    video.className = 'clip__footage';
    video.muted = true;
    video.loop = true;
    video.playsInline = true;
    video.preload = 'auto';
    video.tabIndex = -1;
    video.setAttribute('aria-hidden', 'true');
    // Выбор хранится дольше, чем живёт копия для предпросмотра на сервере:
    // не загрузилась — один раз просим подготовить ролик заново.
    video.addEventListener('error', () => {
      const current = footageState(key).pick;
      if (!current || !current.ready || video.dataset.retried === current.id) return;
      video.dataset.retried = current.id;
      video.dataset.src = '';
      current.ready = false;
      prepareFootage(card);
    });
    // Пока клип стоит, кадр перерисовывается по готовности ролика.
    ['loadeddata', 'seeked'].forEach(name => video.addEventListener(name, () => drawFootage(card)));
    box.insertBefore(video, box.querySelector('.clip__title-overlay'));
  }
  if (!box.querySelector('.clip__composite')) {
    const canvas = document.createElement('canvas');
    canvas.className = 'clip__composite';
    canvas.setAttribute('aria-hidden', 'true');
    box.insertBefore(canvas, box.querySelector('.clip__title-overlay'));
    const bar = document.createElement('div');
    bar.className = 'clip__compbar';
    bar.innerHTML = compBarMarkup(currentTr());
    box.append(bar);
    if (typeof ResizeObserver !== 'undefined') {
      new ResizeObserver(() => drawFootage(card)).observe(box);
    }
  }
}

/* Чистый мастер — тот же исходник, что берёт прожиг: без вшитого заголовка и
   субтитров. В сервисе его отдаёт API; в локальном режиме это соседний файл. */
function swapFootageBase(player, clean) {
  const base = player.dataset.footBase;
  const at = Math.max(0.1, player.currentTime || 0);
  if (!clean) {
    if (!base) return;
    delete player.dataset.footBase;
    player.src = base.split('#')[0] + '#t=' + at;
    player.load();
    return;
  }
  if (base) return;
  const current = player.getAttribute('src') || '';
  const cleanUrl = cleanUrlFor(player);
  if (!cleanUrl) return;
  player.dataset.footBase = current;
  player.addEventListener('error', () => {
    if (player.dataset.footBase !== current) return;
    delete player.dataset.footBase;
    player.src = current;
    player.load();
  }, { once: true });
  player.src = cleanUrl + '#t=' + at;
  player.load();
}

function applyFootagePreview(card) {
  const { box, player } = compositeParts(card);
  if (!box || !player) return;
  const state = footageState(card.dataset.clipKey);
  const pick = state.pick;
  const show = !!pick && card.classList.contains('clip--v') && state.burned !== footageLayoutKey(pick);
  if (!show) {
    if (!box.classList.contains('has-footage')) return;
    box.classList.remove('has-footage');
    footageComposites.delete(card);
    const { video } = compositeParts(card);
    if (video) video.pause();
    player.controls = true;
    player.removeAttribute('tabindex');
    if (!player.dataset.liveBase) swapFootageBase(player, false);
    applySubtitlePreview(card);
    return;
  }
  ensureComposite(card);
  const { video } = compositeParts(card);
  box.classList.add('has-footage');
  // Свои кнопки плеера закрыты холстом; управляет полоса на весь кадр.
  player.controls = false;
  player.tabIndex = -1;
  const src = pick.ready ? `/api/footage/${encodeURIComponent(pick.id)}/preview` : '';
  if (video.dataset.src !== src) {
    video.dataset.src = src;
    if (src) video.src = src;
    else { video.removeAttribute('src'); video.load(); }
  }
  if (!card._footThumb || card._footThumb.dataset.footId !== pick.id) {
    const thumb = new Image();
    thumb.dataset.footId = pick.id;
    thumb.onload = () => drawFootage(card);
    thumb.src = footageThumb(pick.id);
    card._footThumb = thumb;
  }
  video.volume = Math.min(1, Math.max(0, Number(pick.volume) || 0));
  video.muted = player.muted || !(pick.volume > 0);
  swapFootageBase(player, true);
  syncFootageClock(card);
  if (!player.paused && !player.ended) startFootageLoop(card);
  drawFootage(card);
  syncCompBar(card);
  applySubtitlePreview(card);
}

/* Фильтр цветокора для полосы клипа: на чистом мастере — весь, на готовом
   файле — только разница с тем, что уже вшито (как у превью без вставки). */
function footageGradeFilter(card, player) {
  const input = card.querySelector('.clip__title-input');
  const values = input && colorGrades.get(input.dataset.clipId);
  if (!values) return 'none';
  return previewFilter(values, player.dataset.footBase ? null : bakedGradeOf(player)) || 'none';
}

function drawFootage(card) {
  const { box, player, canvas, video } = compositeParts(card);
  const pick = footageState(card.dataset.clipKey).pick;
  if (!canvas || !pick || !box.classList.contains('has-footage')) return;
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width || !height) return;   // карточка скрыта: нарисуем, когда покажут
  const ratio = window.devicePixelRatio || 1;
  const w = Math.round(width * ratio), h = Math.round(height * ratio);
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, width, height);
  const geo = footageGeometry(width, height, pick);
  if (player.readyState >= 2 && player.videoWidth) {
    const band = footageBand(player.videoWidth, player.videoHeight, width, geo.clipH, pick.focus);
    ctx.filter = footageGradeFilter(card, player);
    ctx.drawImage(player, band.sx, band.sy, band.sw, band.sh, 0, geo.clipY, width, geo.clipH);
    ctx.filter = 'none';
  }
  const media = footageFrame(card, video, pick.id);
  if (media) {
    const w = media.videoWidth || media.naturalWidth || media.width;
    const h = media.videoHeight || media.naturalHeight || media.height;
    const place = footagePlacement(w, h, width, geo.footH, pick.scale);
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, geo.footY, width, geo.footH);
    ctx.clip();
    if (place.fill) {
      const cover = footageCover(w, h, width, geo.footH);
      ctx.filter = 'blur(12px) brightness(0.85)';
      ctx.drawImage(media, cover.sx, cover.sy, cover.sw, cover.sh, 0, geo.footY, width, geo.footH);
      ctx.filter = 'none';
    }
    ctx.drawImage(media, place.dx, geo.footY + place.dy, place.dw, place.dh);
    ctx.restore();
  }
}

/* Кадр ролика для холста. Пока ролик перематывается или подгружается, кадра
   у него нет, и прежде на это время в полосе вставала обложка: при частой
   подгонке ролик из неё почти не выходил и выглядел картинкой. Теперь
   последний настоящий кадр запоминается и держится до следующего. Обложка —
   только пока у ролика не было ни одного кадра. */
function footageFrame(card, video, id) {
  let frame = card._footFrame;
  if (video && video.readyState >= 2 && video.videoWidth && !video.seeking) {
    if (!frame) frame = card._footFrame = document.createElement('canvas');
    if (frame.width !== video.videoWidth || frame.height !== video.videoHeight) {
      frame.width = video.videoWidth;
      frame.height = video.videoHeight;
    }
    frame.getContext('2d').drawImage(video, 0, 0);
    frame.dataset.footId = id;
    return frame;
  }
  if (frame && frame.dataset.footId === id) return frame;
  const thumb = card._footThumb;
  return thumb && thumb.complete && thumb.naturalWidth ? thumb : null;
}

function syncCompBar(card) {
  const { player, bar, video } = compositeParts(card);
  if (!bar || !player) return;
  const tr = currentTr();
  const playing = !player.paused && !player.ended;
  const play = bar.querySelector('.clip__compplay');
  if (play.dataset.state !== String(playing)) {
    play.dataset.state = String(playing);
    play.innerHTML = playing ? PAUSE_ICON : PLAY_ICON;
    play.setAttribute('aria-label', playing ? t(tr, 'js_foot_pause', 'Пауза') : t(tr, 'js_foot_play', 'Смотреть'));
  }
  const duration = Number.isFinite(player.duration) ? player.duration : 0;
  const now = player.currentTime || 0;
  const time = `${clock(now)} / ${clock(duration)}`;
  const label = bar.querySelector('.clip__comptime');
  if (label.textContent !== time) label.textContent = time;
  const seek = bar.querySelector('.clip__compseek');
  if (document.activeElement !== seek) seek.value = String(duration ? Math.round((now / duration) * 1000) : 0);
  seek.setAttribute('aria-valuetext', time);
  const mute = bar.querySelector('.clip__compmute');
  if (mute.dataset.state !== String(player.muted)) {
    mute.dataset.state = String(player.muted);
    mute.innerHTML = player.muted ? VOLUME_OFF_ICON : VOLUME_ON_ICON;
    mute.setAttribute('aria-pressed', String(player.muted));
  }
  if (video) {
    const pick = footageState(card.dataset.clipKey).pick;
    video.muted = player.muted || !(pick && pick.volume > 0);
  }
}

function footageLoop() {
  footageRaf = 0;
  footageComposites.forEach(card => {
    const { player } = compositeParts(card);
    if (!card.isConnected || !player || player.paused || player.ended) {
      footageComposites.delete(card);
      return;
    }
    syncFootageClock(card);
    drawFootage(card);
    syncCompBar(card);
  });
  if (footageComposites.size) footageRaf = requestAnimationFrame(footageLoop);
}

function startFootageLoop(card) {
  footageComposites.add(card);
  if (!footageRaf) footageRaf = requestAnimationFrame(footageLoop);
}

/* Ролик в предпросмотре идёт в ногу с клипом: стоит, когда он стоит, и
   показывает ту же секунду, что окажется рядом с этим кадром после прожига.

   Прежде он подгонялся перемоткой при любом отставании больше 0,35 с. Ролик
   стартует на долю секунды позже клипа, отставал, перематывался, на время
   перемотки терял кадр и снова отставал — и так по кругу: в полосе стояла
   обложка вместо видео. Теперь небольшое расхождение выбирается скоростью
   (ролик чуть быстрее или медленнее, на глаз незаметно), перемотка — только
   при большом, при остановке клипа и не поверх незаконченной. */
function syncFootageClock(card) {
  const { player, video } = compositeParts(card);
  const pick = footageState(card.dataset.clipKey).pick;
  if (!video || !player || !pick || !video.getAttribute('src')) return;
  const want = footageClock(pick.start, player.currentTime, pick.duration);
  const drift = footageDrift(want, video.currentTime || 0, video.duration || pick.duration);
  const seek = () => {
    if (video.seeking) return;
    try { video.currentTime = want; } catch { /* метаданные ещё не пришли */ }
  };
  if (player.paused || player.ended) {
    video.playbackRate = 1;
    if (!video.paused) video.pause();
    if (Math.abs(drift) > 0.05) seek();
    return;
  }
  if (Math.abs(drift) > 1.5) {
    video.playbackRate = 1;
    seek();
  } else {
    video.playbackRate = footageCatchUp(drift);
  }
  if (video.paused) video.play().catch(() => {});
}

/* На сколько ролик должен уйти вперёд (минус — назад), с учётом круга: на
   стыке 59,9 и 0,1 — это 0,2 с, а не минута. */
function footageDrift(want, now, duration) {
  let drift = want - now;
  const length = Number(duration) || 0;
  if (length > 0) {
    if (drift > length / 2) drift -= length;
    else if (drift < -length / 2) drift += length;
  }
  return drift;
}

/* Скорость ролика, чтобы догнать клип за пару секунд: не больше ±40%. */
function footageCatchUp(drift) {
  if (Math.abs(drift) < 0.04) return 1;
  return Math.min(1.4, Math.max(0.6, 1 + drift * 0.8));
}

const FOOTAGE_MEDIA_EVENTS = ['play', 'pause', 'seeked', 'timeupdate', 'ended',
                              'loadeddata', 'durationchange', 'volumechange'];

function handleFootageMedia(e) {
  const player = e.target;
  if (!player || !player.matches || !player.matches('.clip__player')) return;
  const box = player.closest('.clip__preview-box');
  if (!box || !box.classList.contains('has-footage')) return;
  const card = player.closest('.clip');
  syncFootageClock(card);
  if (e.type === 'play') startFootageLoop(card);
  drawFootage(card);
  syncCompBar(card);
}

/* Полоса управления и щелчок по кадру: пуск и пауза, перемотка, звук. */
function handleCompositeClick(e) {
  const box = e.target.closest && e.target.closest('.clip__preview-box.has-footage');
  if (!box) return;
  const player = box.querySelector('.clip__player');
  if (e.target.closest('.clip__compmute')) {
    player.muted = !player.muted;
    syncCompBar(box.closest('.clip'));
    return;
  }
  if (e.target.closest('.clip__compplay') || e.target.closest('.clip__composite')) {
    if (player.paused || player.ended) player.play().catch(() => {});
    else player.pause();
  }
}

function handleCompositeInput(e) {
  const seek = e.target;
  if (!seek.matches || !seek.matches('.clip__compseek')) return;
  const box = seek.closest('.clip__preview-box');
  const player = box && box.querySelector('.clip__player');
  if (!player || !Number.isFinite(player.duration)) return;
  player.currentTime = (Number(seek.value) / 1000) * player.duration;
}

/* Наведение на обложку в библиотеке — короткий немой отрывок ролика вместо
   кадра: что внутри, видно без выбора. Отрывок сервер делает один раз
   (/api/footage/{id}/teaser), до его готовности остаётся обложка. Задержка —
   чтобы проход курсора через сетку не запускал десяток загрузок. */
let footageHoverTimer = 0;
const reduceMotion = () => window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function startTeaser(button) {
  const media = button.querySelector('.clip__foot-tilemedia');
  if (!media || media.querySelector('.clip__foot-teaser') || reduceMotion()) return;
  const video = document.createElement('video');
  video.className = 'clip__foot-teaser';
  video.muted = true;
  video.loop = true;
  video.playsInline = true;
  video.setAttribute('aria-hidden', 'true');
  video.addEventListener('playing', () => video.classList.add('is-on'));
  video.src = `/api/footage/${encodeURIComponent(button.dataset.footId)}/teaser`;
  media.append(video);
  video.play().catch(() => {});
}

function stopTeaser(button) {
  const video = button.querySelector('.clip__foot-teaser');
  if (!video) return;
  video.pause();
  video.removeAttribute('src');
  video.load();
  video.remove();
}

function handleFootageHover(e) {
  const button = e.target.closest && e.target.closest('.clip__foot-tilebtn[data-foot-id]');
  if (!button || (e.pointerType && e.pointerType !== 'mouse')) return;
  const related = e.relatedTarget;
  if (related && button.contains(related)) return;   // переход между детьми плитки
  clearTimeout(footageHoverTimer);
  if (e.type === 'pointerover' || e.type === 'focusin') {
    footageHoverTimer = setTimeout(() => startTeaser(button), 150);
  } else {
    stopTeaser(button);
  }
}

function setFootageStatus(card, text, kind) {
  const status = card.querySelector('.clip__foot-status');
  if (!status) return;
  status.textContent = text;
  status.className = 'clip__foot-status' + (kind ? ' is-' + kind : '');
}

/* Рабочая копия и копия для предпросмотра. Свой ролик готов с загрузки,
   пресет готовится при первом выборе: у 4K это до минуты, дальше мгновенно. */
async function prepareFootage(card) {
  const key = card.dataset.clipKey;
  const pick = footageState(key).pick;
  if (!pick) return;
  if (pick.ready) { applyFootagePreview(card); return; }
  const tr = currentTr();
  const id = pick.id;
  setFootageStatus(card, t(tr, 'js_foot_preparing', 'Готовлю ролик: у 4K это до минуты…'), 'busy');
  try {
    const res = await fetch(`/api/footage/${encodeURIComponent(id)}/prepare`, { method: 'POST' });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(workErrorMessage(data.detail, String(res.status)));
    const current = footageState(key).pick;
    if (!current || current.id !== id) return;   // пока ждали, выбрали другой ролик
    current.ready = true;
    current.duration = Number(data.duration) || current.duration || 60;
    current.hasAudio = !!data.has_audio;
    current.start = Math.min(Number(current.start) || 0, Math.max(0, current.duration - 1));
    storeFootage(card);
    const catalog = await loadFootageCatalog().catch(() => null);
    const item = catalog && (catalog.items || []).find(entry => entry.id === id);
    if (item) { item.ready = true; item.duration = current.duration; }
    setFootageStatus(card, '');
    syncFootagePick(card);
  } catch (err) {
    const current = footageState(key).pick;
    if (current && current.id === id) {
      setFootageStatus(card, [pilotPauseMessage(), footageBusyMessage()].includes(err.message)
        ? err.message
        : t(tr, 'js_foot_prepare_err',
          'Не удалось подготовить ролик. Выберите другой или повторите позже.'), 'error');
    }
  }
}

async function pickFootage(card, id) {
  const data = await loadFootageCatalog().catch(() => null);
  const item = data && (data.items || []).find(entry => entry.id === id);
  if (!item) return;
  const state = footageState(card.dataset.clipKey);
  if (state.pick && state.pick.id === id) return;
  // Новый ролик наследует раскладку прошлого: её уже подобрали под этот клип.
  // Начало — с нуля: у другого ролика оно своё.
  const keep = state.pick
    ? { position: state.pick.position, share: state.pick.share, focus: state.pick.focus,
        volume: state.pick.volume, scale: state.pick.scale } : {};
  state.pick = { ...FOOTAGE_DEFAULTS, ...keep, id: item.id, title: item.title, kind: item.kind,
                 media_type: item.media_type || 'video',
                 duration: Number(item.duration) || 60, ready: !!item.ready, start: 0,
                 hasAudio: item.has_audio === false || item.media_type === 'image' ? false : undefined };
  commitFootage(card);
  setFootageStatus(card, '');
  syncFootagePick(card);
  prepareFootage(card);
}

function setFootageAddStatus(card, text, kind) {
  const status = card.querySelector('.clip__foot-addstatus');
  if (!status) return;
  status.textContent = text;
  status.className = 'clip__foot-addstatus' + (kind ? ' is-' + kind : '');
}

/* Новый свой ролик в библиотеке: показать раздел «Своё» и сразу поставить
   ролик во вставку — за этим его и добавляли. */
async function footageAdded(card, item) {
  const key = typeof card === 'string' ? card : card && card.dataset.clipKey;
  const fallback = typeof card === 'string' ? null : card;
  const currentCard = () => key ? stageCard(key)
    : (fallback && fallback.isConnected ? fallback : null);
  loadFootageCatalog(true);
  let target = currentCard();
  // A running result can replace an untouched card while the catalog request
  // is in flight. Apply the refreshed grid to whichever node currently owns
  // this stable clip key, repeating if another replacement lands mid-refresh.
  while (target) {
    const panel = target.querySelector('.clip__footpanel');
    if (!panel) return;
    panel.dataset.cat = 'own';
    await fillFootageGrid(target);
    const latest = currentCard();
    if (latest === target) break;
    target = latest;
  }
  if (!target) return;
  target = currentCard();
  if (!target) return;
  setFootageAddStatus(target, t(currentTr(), 'js_foot_added', 'Добавлено в библиотеку.'), 'success');
  if (item && item.id) pickFootage(target, item.id);
}

/* Загрузка файла. XMLHttpRequest, а не fetch: у fetch нет хода отправки, а
   ролик на сотни мегабайт без процентов выглядит зависшим. Тело запроса и
   есть файл, название едет заголовком (маршрут /api/footage/upload). */
function uploadFootage(card, file) {
  const panel = card.querySelector('.clip__footpanel');
  const clipKey = card.dataset.clipKey;
  const updateStatus = (text, kind) => {
    const current = clipKey ? stageCard(clipKey) : null;
    if (current) setFootageAddStatus(current, text, kind);
  };
  const tr = currentTr();
  const limit = Number(panel.dataset.uploadMb) || 500;
  if (file.size > limit * 1024 * 1024) {
    updateStatus(t(tr, 'js_foot_too_big', 'Файл больше {n} МБ.').replace('{n}', limit), 'error');
    return;
  }
  const fail = detail => updateStatus(detail ||
    t(tr, 'js_foot_add_err', 'Не удалось добавить файл.'), 'error');
  const xhr = new XMLHttpRequest();
  xhr.open('POST', '/api/footage/upload');
  xhr.setRequestHeader('Content-Type', 'application/octet-stream');
  xhr.setRequestHeader('X-Footage-Name', encodeURIComponent(file.name));
  xhr.upload.onprogress = ev => {
    if (!ev.lengthComputable) return;
    updateStatus(t(tr, 'js_foot_uploading', 'Загружаю: {n}%')
      .replace('{n}', Math.round((ev.loaded / ev.total) * 100)), 'busy');
  };
  xhr.upload.onload = () => updateStatus(
    t(tr, 'js_foot_processing', 'Готовлю рабочую копию…'), 'busy');
  xhr.onload = () => {
    let data = {};
    try { data = JSON.parse(xhr.responseText); } catch { /* не JSON — общий текст ошибки */ }
    if (xhr.status >= 200 && xhr.status < 300) footageAdded(clipKey, data);
    else fail(workErrorMessage(data.detail));
  };
  xhr.onerror = () => fail(t(tr, 'js_foot_upload_uncertain',
    'Связь прервалась: файл мог уже добавиться. Проверьте раздел «Своё»; если файла там нет, можно безопасно выбрать тот же файл ещё раз.'));
  updateStatus(t(tr, 'js_foot_uploading', 'Загружаю: {n}%').replace('{n}', 0), 'busy');
  xhr.send(file);
}

async function addFootageLink(card) {
  const field = card.querySelector('.clip__foot-url');
  const button = card.querySelector('.clip__foot-linkbtn');
  const url = field ? field.value.trim() : '';
  if (!url || (button && button.disabled)) return;
  const tr = currentTr();
  if (button) button.disabled = true;
  setFootageAddStatus(card, t(tr, 'js_foot_linking', 'Скачиваю и готовлю: обычно до минуты…'), 'busy');
  try {
    const res = await fetch('/api/footage/link', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(workErrorMessage(data.detail));
    field.value = '';
    await footageAdded(card, data);
  } catch (err) {
    setFootageAddStatus(card, err.message || t(tr, 'js_foot_add_err', 'Не удалось добавить видео.'), 'error');
  } finally {
    if (button) button.disabled = false;
  }
}

/* Удаление своего ролика — в два нажатия: рабочую копию не вернуть, а кнопка
   стоит на плитке, по которой легко попасть мимо. */
async function deleteFootage(card, button) {
  const tr = currentTr();
  if (button.dataset.armed !== '1') {
    button.dataset.armed = '1';
    button.classList.add('is-armed');
    button.textContent = t(tr, 'js_foot_delete_sure', 'Точно удалить?');
    setTimeout(() => {
      if (!button.isConnected) return;
      button.dataset.armed = '';
      button.classList.remove('is-armed');
      button.textContent = t(tr, 'js_foot_delete', 'Удалить');
    }, 4000);
    return;
  }
  const id = button.dataset.footId;
  button.disabled = true;
  const res = await fetch('/api/footage/' + encodeURIComponent(id), { method: 'DELETE' }).catch(() => null);
  if (!res || !res.ok) {
    const data = res ? await res.json().catch(() => ({})) : {};
    setFootageAddStatus(card, workErrorMessage(data.detail,
      t(currentTr(), 'js_foot_delete_err', 'Не удалось удалить файл. Повторите позже.')), 'error');
    button.disabled = false;
    return;
  }
  // Ролик мог стоять во вставке — и у этого клипа, и у других открытых.
  document.querySelectorAll('.clip').forEach(other => {
    const state = footageState(other.dataset.clipKey);
    if (state.pick && state.pick.id === id) {
      state.pick = null;
      commitFootage(other);
      syncFootagePick(other);
    }
  });
  loadFootageCatalog(true);
  fillFootageGrid(card);
}

async function handleFootageClick(e) {
  const target = e.target;
  const card = target.closest && target.closest('.clip');
  const panel = card && target.closest('.clip__footpanel');
  if (!panel) return;
  const state = footageState(card.dataset.clipKey);
  const chip = target.closest('.clip__foot-chip');
  if (chip) { panel.dataset.cat = chip.dataset.cat; fillFootageGrid(card); return; }
  if (target.closest('.clip__foot-plus')) {
    panel.dataset.cat = 'own';
    await fillFootageGrid(card);
    panel.querySelector('.clip__foot-add').open = true;
    return;
  }
  const del = target.closest('.clip__foot-del');
  if (del) { deleteFootage(card, del); return; }
  const tile = target.closest('.clip__foot-tilebtn');
  if (tile) { pickFootage(card, tile.dataset.footId); return; }
  const pos = target.closest('.clip__foot-posbtn');
  if (pos && state.pick) {
    state.pick.position = pos.dataset.position === 'top' ? 'top' : 'bottom';
    commitFootage(card);
    syncFootagePick(card);
    return;
  }
  if (target.closest('.clip__foot-remove')) {
    state.pick = null;
    commitFootage(card);
    syncFootagePick(card);
    return;
  }
  if (target.closest('.clip__foot-linkbtn')) addFootageLink(card);
}

function handleFootageInput(e) {
  const target = e.target;
  const name = target.dataset && target.dataset.foot;
  const card = name && target.closest && target.closest('.clip');
  if (!card || !target.closest('.clip__footpanel')) return;
  const pick = footageState(card.dataset.clipKey).pick;
  if (!pick) return;
  pick[name] = Number(target.value);
  commitFootage(card);
  syncFootagePick(card);
}

function handleFootageChange(e) {
  const target = e.target;
  if (!target.matches || !target.matches('.clip__foot-file')) return;
  const card = target.closest('.clip');
  const file = target.files && target.files[0];
  target.value = '';   // тот же файл можно выбрать снова после ошибки
  if (card && file) uploadFootage(card, file);
}

/* После прожига и возврата: что теперь вшито в файл. Плеер к этому моменту
   уже показывает новый файл, так что предпросмотр поверх него снимается. */
function settleFootage(card, data) {
  const player = card.querySelector('.clip__player');
  if (player) delete player.dataset.footBase;
  const state = footageState(card.dataset.clipKey);
  if (data.restored) state.burned = null;
  else if ('footage' in data) state.burned = data.footage && state.pick ? footageLayoutKey(state.pick) : null;
  storeFootage(card);
  syncFootagePick(card);
}

/* Вернулись к исходнику (полоса «Версии» → «Исходник»): видео без правок, и
   поверх него тоже ничего. Всё выбранное для этой карточки снимается — трек,
   вставка, цветокоррекция, заголовок в кадре, — иначе предпросмотр показывал
   бы исходник с прежними слоями, будто они ещё на месте. Те же действия, что
   у «убрать трек», «Убрать вставку», «Сбросить» и крестика заголовка; их
   можно вернуть так же, как выбирали. Зовётся для каждой карточки пары. */
function clearClipPicks(card) {
  const input = card.querySelector('.clip__title-input');
  if (!input) return;
  if (musicPlay.card === card) stopMusic();
  if (musicPicks.has(card.dataset.clipKey)) {
    saveMusicPick(card, null);
    syncMusicPick(card);
  }
  const foot = footageState(card.dataset.clipKey);
  if (foot.pick || foot.burned) {
    foot.pick = null;
    foot.burned = null;
    commitFootage(card);
    syncFootagePick(card);
  }
  const grade = colorGrades.get(input.dataset.clipId);
  const neutral = colorDefaults(titleStyleMeta);
  if (grade && neutral) {
    Object.assign(grade, neutral);
    syncColorControls(card, grade);
    applyColorPreview(card);
  }
  titleOff.add(input.dataset.clipId);
  syncTitleOff(card);
}

/* --- Скачать то, что видно в окне (план субтитров, этап 6) -----------------
   Клип после нарезки чистый: заголовок, субтитры, цвет, музыка и вставка
   ложатся в файл по «Вшить в MP4». «Скачать» отдаёт файл, а не окно, и молча
   отдать голый клип человеку, который видел его оформленным, — обман. Окно
   помнит, какое оформление вшито в файл (строкой — по ней и сравнивает), и
   при расхождении «Скачать» сначала спрашивает: вшить и скачать, вернуться к
   правке или скачать как есть. */
const bakedDecor = new Map();   // domKey -> строка оформления, вшитого в файл

const NO_DECOR = { title: null, subs: null, color: null, music: null, footage: null };

/* Оформление, которое ушло бы в файл по «Вшить в MP4» сейчас. */
function decorParts(card) {
  const input = card.querySelector('.clip__title-input');
  const key = input.dataset.clipId;
  const grade = pickColorGrade(colorGrades.get(key));
  const graded = !!grade && Object.keys(NEUTRAL_GRADE)
    .some(name => Math.abs(Number(grade[name] ?? NEUTRAL_GRADE[name]) - NEUTRAL_GRADE[name]) > 0.001);
  const sub = card.dataset.words ? subtitleStates.get(key) : null;
  const pick = musicPicks.get(card.dataset.clipKey);
  const title = input.value.trim();
  return {
    title: title && !titleOff.has(key)
      ? { text: title, style: pickStyle(titleStyles.get(key)), profile: input.dataset.style || '' } : null,
    subs: sub && sub.enabled ? { style: sub.style, position: sub.position } : null,
    color: graded ? grade : null,
    // Как в musicForBurn: трек, который сервер не вшивает, в файл не попадёт.
    music: pick && pick.burn !== false && musicBurnFlag !== false
      ? [pick.id, pick.source, pick.start, pick.length, pick.offset, pick.volume, pick.clipVolume] : null,
    footage: footageForBurn(card),
  };
}

/* Что вшито в файл активной версии. Субтитры версия хранит сама, про музыку
   и вставку знает, есть ли они в ней; заголовок и цвет — такие, с какими
   карточка открылась: она открывается с тем, что записано в клип. */
function bakedParts(card) {
  const input = card.querySelector('.clip__title-input');
  const entry = clipVersions.get(input.dataset.clipId);
  const versions = (entry && entry.versions) || [];
  const active = versions.find(v => entry.active && (v.version_id || v.id) === entry.active)
    || versions.find(v => v.active) || null;
  const burned = active ? active.subtitles || null : null;
  // Клип со словами, в который ничего не вшито, — исходник после нарезки.
  if (card.dataset.words && !burned) return NO_DECOR;
  const now = decorParts(card);
  // Субтитры старых клипов вшиты при нарезке, и вкладки у них нет — как в decorParts.
  const subs = card.dataset.words && burned && burned !== 'off'
    ? normalizeSubState({ enabled: true, ...burned }) : null;
  return {
    title: active && active.title_off ? null : now.title,
    subs: subs ? { style: subs.style, position: subs.position } : null,
    color: now.color,
    music: active && active.music ? now.music : null,
    footage: active && active.footage ? now.footage : null,
  };
}

function markBaked(card) {
  const input = card && card.querySelector('.clip__title-input');
  if (!input) return;
  bakedDecor.set(input.dataset.clipId, JSON.stringify(bakedParts(card)));
  syncDownloadCta(card);
}

/* Оформление карточки, если оно расходится с файлом, иначе null. */
function unbakedDecor(card) {
  const input = card && card.querySelector('.clip__title-input');
  if (!input || !bakedDecor.has(input.dataset.clipId)) return null;
  const now = decorParts(card);
  return JSON.stringify(now) === bakedDecor.get(input.dataset.clipId) ? null : now;
}

/* Вкладка, с которой начинать правку: первая, где окно расходится с файлом. */
function firstUnbakedTab(card) {
  const input = card.querySelector('.clip__title-input');
  const now = decorParts(card);
  let baked = NO_DECOR;
  try {
    baked = JSON.parse(bakedDecor.get(input.dataset.clipId)) || NO_DECOR;
  } catch {
    baked = NO_DECOR;
  }
  const has = tab => !!card.querySelector(`.clip__tab[data-tab="${tab}"]`);
  const order = ['subs', 'title', 'color', 'music', 'footage'];
  return order.find(part => has(part) && JSON.stringify(now[part]) !== JSON.stringify(baked[part]))
    || (has('subs') ? 'subs' : 'title');
}

function openDecorTab(card, tab) {
  STAGE_TAB = tab;
  selectClipTab(card, tab);
  const btn = card.querySelector(`.clip__tab[data-tab="${tab}"]`);
  if (btn) {
    btn.scrollIntoView({ block: 'nearest', behavior: REDUCED ? 'auto' : 'smooth' });
    btn.focus({ preventScroll: true });
  }
}

/* Что именно ляжет в файл — под кнопкой «Вшить и скачать». */
function decorSummary(now, tr) {
  const items = [];
  if (now.subs) {
    items.push(`${t(tr, 'js_dl_sum_subs', 'субтитры')}: ${subStyleName(tr, now.subs.style)}, ` +
               subPositionName(tr, now.subs.position).toLowerCase());
  }
  if (now.title) items.push(t(tr, 'js_dl_sum_title', 'заголовок'));
  if (now.color) items.push(t(tr, 'js_dl_sum_color', 'цвет'));
  if (now.music) items.push(t(tr, 'js_dl_sum_music', 'музыка'));
  if (now.footage) items.push(t(tr, 'js_dl_sum_footage', 'вставка'));
  return items.length ? items.join(' · ') : t(tr, 'js_dl_sum_none', 'чистый клип, без оформления');
}

/* Главная кнопка подвала одна (2026-10-12): «Скачать», «Вшить в MP4» и
   «Вшить во все» были тремя кнопками, и человек сам должен был понять, что
   сначала вшить, а потом скачать. Теперь кнопка знает это сама: в файле не
   то, что видно в окне, — «Вшить и скачать», и одним нажатием; всё вшито —
   просто «Скачать». Под ней мелко — что именно ляжет в файл. Остальное
   (вшить без скачивания, вшить во все клипы, исходник без оформления) — в
   меню у стрелки: нужно редко, но должно быть под рукой. */
function syncDownloadCta(card) {
  const btn = card && card.querySelector('.clip__download');
  if (!btn || card.dataset.burning) return;
  const tr = currentTr();
  const now = unbakedDecor(card);
  const fmt = btn.dataset.fmt || '';
  const label = btn.querySelector('.clip__dl-label');
  const text = now ? `${t(tr, 'js_dl_burn', 'Вшить и скачать')} ${fmt}`
                   : `${t(tr, 'js_dl_169', 'Скачать')} ${fmt}`;
  if (label && label.textContent !== text) label.textContent = text;
  btn.classList.toggle('is-burn', !!now);
  // Плеер и наложения — по тому же сравнению (syncLiveBase). Пока карточка
  // принимает ответ прожига, файл и отметка «вшито» ещё не сошлись.
  if (card.dataset.clipKey === STAGE_KEY && !card.dataset.settling) applySubtitlePreview(card);
  const note = card.querySelector('.clip__dl-note');
  if (note) {
    note.hidden = !now;
    note.textContent = now
      ? t(tr, 'js_dl_into_file', 'В файл ляжет: {list}').replace('{list}', decorSummary(now, tr)) : '';
  }
}

/* Кнопка на время прожига: занята и говорит об этом. */
function setDownloadBusy(card, busy, tr) {
  const btn = card.querySelector('.clip__download');
  const more = card.querySelector('.clip__dl-more');
  if (busy) {
    card.dataset.burning = '1';
    closeDownloadMenu(card);
    if (btn) {
      btn.classList.add('is-busy');
      btn.setAttribute('aria-disabled', 'true');
      const label = btn.querySelector('.clip__dl-label');
      if (label) label.textContent = t(tr, 'js_burning', 'Вшиваю…');
    }
    if (more) more.disabled = true;
    return;
  }
  delete card.dataset.burning;
  if (btn) {
    btn.classList.remove('is-busy');
    btn.removeAttribute('aria-disabled');
  }
  if (more) more.disabled = false;
  syncDownloadCta(card);
}

/* Клипы прогона, в файлах которых не то, что видно в окне. Пара карточек
   одного момента (чат и модель) — один файл, поэтому по одной на ссылку. */
function unbakedCards() {
  const seen = new Set();
  return Array.from(document.querySelectorAll('#clipsList .clip')).filter(card => {
    const input = card.querySelector('.clip__title-input');
    const url = input && input.dataset.url;
    if (!url || seen.has(url)) return false;
    seen.add(url);
    return !!unbakedDecor(card);
  });
}

function closeDownloadMenu(card) {
  const menu = card && card.querySelector('.clip__dl-menu');
  if (menu) menu.remove();
  const more = card && card.querySelector('.clip__dl-more');
  if (more) more.setAttribute('aria-expanded', 'false');
}

function openDownloadMenu(card, tr) {
  const group = card.querySelector('.clip__dl');
  const more = card.querySelector('.clip__dl-more');
  if (!group || !more) return;
  const own = !!unbakedDecor(card);
  const others = unbakedCards().length;
  const item = (act, name, hint, disabled) => `<button type="button" role="menuitem"
      class="clip__dl-item" data-dl-act="${act}"${disabled ? ' disabled' : ''}>
      <span class="clip__dl-item-name">${esc(name)}</span>
      ${hint ? `<span class="clip__dl-item-hint">${esc(hint)}</span>` : ''}</button>`;
  const menu = document.createElement('div');
  menu.className = 'clip__dl-menu';
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', t(tr, 'js_dl_more', 'Ещё: вшить без скачивания, исходник'));
  menu.innerHTML = [
    own ? item('burn', t(tr, 'js_dl_only_burn', 'Только вшить'),
               t(tr, 'js_dl_only_burn_hint', 'Записать в файл, не скачивая')) : '',
    others
      ? item('burn-all', t(tr, 'js_dl_burn_all', 'Вшить во все клипы'),
             t(tr, 'js_dl_burn_all_hint', 'Не вшито в {n} — у каждого своё оформление')
               .replace('{n}', String(others)))
      : item('burn-all', t(tr, 'js_dl_burn_all', 'Вшить во все клипы'),
             t(tr, 'js_dl_burn_all_none', 'Во всех клипах всё вшито'), true),
    '<i class="clip__dl-sep" role="separator"></i>',
    item('source', t(tr, 'js_dl_source', 'Скачать исходник'),
         t(tr, 'js_dl_source_hint', 'Без субтитров, заголовка, музыки и вставки')),
  ].join('');
  group.append(menu);
  more.setAttribute('aria-expanded', 'true');
  const first = menu.querySelector('.clip__dl-item:not([disabled])');
  if (first) first.focus();
}

/* Исходник: чистый мастер с сервера (GET /api/clips/source), той же формы,
   что главная кнопка, — 9:16 или 16:9. */
function downloadSource(card, tr) {
  const input = card.querySelector('.clip__title-input');
  const btn = card.querySelector('.clip__download');
  if (!input || !btn) return;
  const vertical = btn.dataset.fmt === '9:16' && isValidClipUrl(input.dataset.vurl);
  const clip = vertical ? input.dataset.vurl : input.dataset.url;
  const url = '/api/clips/source?' + new URLSearchParams({
    clip: decodeURI(clip), target: vertical ? 'vertical' : 'horizontal' }).toString();
  const title = input.value.trim() || 'clip';
  const status = card.querySelector('.clip__title-status');
  // Расширение — по адресу самого клипа: у маршрута исходника его нет.
  forceDownload(url, downloadName(`${title} — ${t(tr, 'js_dl_source_name', 'исходник')}`, clip))
    .then(ok => {
      if (ok || !status) return;
      status.textContent = t(tr, 'js_dl_source_err', 'Исходник не скачался. Обновите страницу и попробуйте ещё раз.');
      status.className = 'clip__title-status is-error';
    });
}

function handleDownloadMenuClick(e) {
  const target = e.target;
  if (!target || !target.closest) return;
  const card = target.closest('.clip');
  // Клик мимо меню его закрывает — как у любого всплывающего меню.
  document.querySelectorAll('.clip__dl-menu').forEach(menu => {
    const owner = menu.closest('.clip');
    if (menu.contains(target) || (owner === card && target.closest('.clip__dl-more'))) return;
    closeDownloadMenu(owner);
  });
  if (!card) return;
  const more = target.closest('.clip__dl-more');
  if (more) {
    e.preventDefault();
    if (card.querySelector('.clip__dl-menu')) closeDownloadMenu(card);
    else openDownloadMenu(card, currentTr());
    return;
  }
  const act = target.closest('[data-dl-act]');
  if (!act || act.disabled) return;
  e.preventDefault();
  closeDownloadMenu(card);
  const tr = currentTr();
  if (act.dataset.dlAct === 'burn') burnSingleCard(card, tr);
  else if (act.dataset.dlAct === 'burn-all') burnAllCards(tr, card);
  else if (act.dataset.dlAct === 'source') downloadSource(card, tr);
}

/* Клавиши в меню: стрелки ходят по пунктам, Esc закрывает и возвращает фокус
   на стрелку. Esc не должен закрыть всё окно клипа — дальше он не идёт. */
function handleDownloadMenuKey(e) {
  const menu = e.target && e.target.closest && e.target.closest('.clip__dl-menu');
  if (!menu) return;
  const items = Array.from(menu.querySelectorAll('.clip__dl-item:not([disabled])'));
  const at = items.indexOf(document.activeElement);
  if (e.key === 'Escape') {
    e.preventDefault();
    e.stopImmediatePropagation();
    const card = menu.closest('.clip');
    closeDownloadMenu(card);
    const more = card && card.querySelector('.clip__dl-more');
    if (more) more.focus();
  } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    if (!items.length) return;
    const step = e.key === 'ArrowDown' ? 1 : -1;
    items[(at + step + items.length) % items.length].focus();
  } else if (e.key === 'Home' || e.key === 'End') {
    e.preventDefault();
    if (items.length) items[e.key === 'Home' ? 0 : items.length - 1].focus();
  }
}

/* Вшить всё, что видно в окне, и отдать получившийся файл. */
async function burnAndDownload(card, tr) {
  const epoch = accountEpoch;
  if (card.dataset.burning) return;
  if (!unbakedDecor(card)) {
    downloadCard(card);
    return;
  }
  const res = await burnSingleCard(card, tr);
  if (res.ok && !disposed && epoch === accountEpoch && card.isConnected) downloadCard(card);
}

function downloadCard(card) {
  const btn = card && card.querySelector('.clip__download');
  if (btn && btn.href) startDownload(btn);
}

/* Подпись кнопки следует за правками: любой клик или ввод в карточке может
   изменить оформление. Пересчёт — раз за кадр, после обработчиков правки. */
let ctaSyncFrame = 0;
const ctaSyncCards = new Set();
function handleCtaSync(e) {
  const card = e.target && e.target.closest && e.target.closest('.clip');
  if (!card) return;
  ctaSyncCards.add(card);
  twinCards(card).forEach(twin => ctaSyncCards.add(twin));
  if (ctaSyncFrame) return;
  ctaSyncFrame = requestAnimationFrame(() => {
    ctaSyncFrame = 0;
    ctaSyncCards.forEach(one => syncDownloadCta(one));
    ctaSyncCards.clear();
  });
}

function handleClipTabClick(e) {
  const btn = e.target.closest && e.target.closest('.clip__tab');
  if (!btn) return;
  STAGE_TAB = STAGE_TAB === btn.dataset.tab ? null : btn.dataset.tab;
  selectClipTab(btn.closest('.clip'), STAGE_TAB);
}

function handleClipTabKey(e) {
  const btn = e.target && e.target.closest && e.target.closest('.clip__tab');
  if (!btn) return;
  const tabs = Array.from(btn.closest('.clip__tabs').querySelectorAll('.clip__tab'));
  const at = tabs.indexOf(btn);
  let next = -1;
  if (e.key === 'ArrowRight') next = (at + 1) % tabs.length;
  else if (e.key === 'ArrowLeft') next = (at - 1 + tabs.length) % tabs.length;
  else if (e.key === 'Home') next = 0;
  else if (e.key === 'End') next = tabs.length - 1;
  if (next < 0) return;
  e.preventDefault();
  tabs[next].focus();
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
  const deleteLabel = t(tr, 'js_clip_delete_n', 'Удалить: {rank}')
    .replace('{rank}', rankLabel) + (titleVal ? `. ${titleVal}` : '');
  const replaceLabel = t(tr, 'js_clip_replace_n', 'Заменить: {rank}')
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
  // Дорезанный клип отличим от нарезанных прогоном: человек только что
  // попросил его и ищет глазами. «Слабее» — момент нашёлся повторным поиском,
  // когда сильные моменты прогона кончились: честнее сказать заранее.
  if (c.added_by === 'extend') {
    marks.push(`<span class="cliptile__mark cliptile__mark--new">${
      t(tr, 'js_clip_new', 'Новый')}</span>`);
  }
  if (c.weak) {
    marks.push(`<span class="cliptile__mark" title="${esc(t(tr, 'js_clip_weak_h',
      'Сильные моменты прогона закончились — этот нашёлся повторным поиском'))}">${
      t(tr, 'js_clip_weak', 'Момент слабее')}</span>`);
  }

  // Плитка — не кнопка, а группа: внутри кнопки нельзя держать другую кнопку,
  // а у плитки их две — открыть клип и удалить его. Панель действий в разметке
  // всегда, видна она только в колоде с классом clipdeck--manage (syncManage):
  // окончание прогона не пересобирает плитки ради одной кнопки.
  return `<div class="cliptile${hero ? ' cliptile--top' : ''}"
      data-clip-key="${esc(domKey)}" data-server-key="${esc(clipServerKey(c))}"
      data-rank="${i + 1}" data-src-name="${esc(srcName)}">
      <button type="button" class="cliptile__open" aria-label="${esc(openLabel)}">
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
      </button>
      <div class="cliptile__actions">
        <button type="button" class="cliptile__act cliptile__act--replace"
                aria-label="${esc(replaceLabel)}" title="${esc(t(tr, 'js_clip_replace', 'Заменить клип'))}">
          ${SWAP_ICON}
        </button>
        <button type="button" class="cliptile__act cliptile__act--delete"
                aria-label="${esc(deleteLabel)}" title="${esc(t(tr, 'js_clip_delete', 'Удалить клип'))}">
          ${TRASH_ICON}
        </button>
      </div>
    </div>`;
}

const SWAP_ICON = `<svg width="16" height="16" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
  <path d="M4 7.5h10.5M12 4.5l3 3-3 3M16 12.5H5.5M8 9.5l-3 3 3 3"
        fill="none" stroke="currentColor" stroke-width="1.8"
        stroke-linecap="round" stroke-linejoin="round"/></svg>`;

const TRASH_ICON = `<svg width="16" height="16" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
  <path d="M3.5 5.5h13M8 5.5V3.8h4v1.7M5.2 5.5l.9 11h7.8l.9-11M8.4 8.5v5.5M11.6 8.5v5.5"
        fill="none" stroke="currentColor" stroke-width="1.8"
        stroke-linecap="round" stroke-linejoin="round"/></svg>`;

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
  // Список с сервера запоминается целиком: «Отменить» возвращает клип из
  // него, а не просит сервер заново. Рисуются только клипы, которые сейчас не
  // удаляются и не удалены.
  LAST_CLIPS = clips || [];
  LAST_PARTIAL = !!partial;
  clips = LAST_CLIPS.filter(c => !clipHidden(c));

  // Раздела «Готовые клипы» с деком и итогом нет в истории: там окно правки
  // открывается само по себе (ClipStage без дека), и карточки нужны только
  // в стопке окна. Всё, что про дек и итог, делается, только если они есть.
  if ($('clips-section')) show('clips-section');
  const tr = currentTr();
  const wantVertical = LAST_VERTICAL && LAST_VERTICAL !== 'off';

  // Сохраняем исходные данные клипов для восстановления повреждённых карточек
  const curRun = CURRENT_RUN_ID || '';
  (clips || []).forEach((c, i) => storeClipData(c, i, curRun));

  // Пока нарезка идёт, итог не показывается: он подводит черту («столько-то
  // клипов, столько-то с субтитрами»), а черта по половине работы — враньё.
  // Сами карточки при этом видны сразу, ради чего всё и делалось.
  // Число готовых — другое дело: оно не итог, а счёт, и растёт на глазах.
  if (partial) {
    if ($('clipsVerdict')) $('clipsVerdict').innerHTML = '';
    setClipsCount(clips.length);
  } else renderVerdict(clips, tr, wantVertical);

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
                                       c.title_profile || c.subtitle_style || 'tiktok_classic', c.title_style);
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
  // обязан пересобраться с бейджем. Место — тоже: после удаления клипа
  // соседи сдвигаются вверх. Тронутые узлы не пересобираются, им место
  // переписывает syncRanks.
  const cards = [];
  const tiles = [];
  for (const entry of entries) {
    if (!entry.key) { tiles.push(entry); continue; }   // заголовок группы — только в деке
    const { clip, rank, key, opts } = entry;
    const sig = clipSignature(clip) + '|' + JSON.stringify(opts) + '|' + rank;
    cards.push({ key, sig, html: clipCard(clip, rank, tr, wantVertical, key, opts) });
    tiles.push({ key, sig, html: clipTile(clip, rank, tr, wantVertical, key, opts) });
  }
  // Добавления, которые ещё режутся, — заготовки в конце колоды. Карточек на
  // сцене у них нет: открывать пока нечего.
  const placeholders = pendingTiles(tr, clips);
  placeholders.forEach(entry => tiles.push(entry));
  // Удалили всё: пустая колода без слов выглядела бы поломкой.
  if (!cards.length && !placeholders.length && (LAST_CLIPS.length ||
      Array.from(GONE_CLIPS).some(k => k.startsWith(CURRENT_JOB + ':')))) {
    tiles.push({ html: `<p class="clipdeck__empty">${
      esc(t(tr, 'js_clips_all_deleted', 'Все клипы удалены'))}</p>` });
  }

  // Ширина колонки зависит от пропорции кадров, а она в прогоне одна на всех.
  // Считаем по большинству: даже когда 9:16 вышел не у каждого клипа, колонку
  // задаёт тот формат, которого в деке больше.
  const deck = $('clipDeck');
  if (deck) {
    const verticalCount = clips.filter(c => c.vertical_url || isNativeVertical(c)).length;
    deck.classList.toggle('clipdeck--v', verticalCount * 2 > clips.length);
    deck.classList.toggle('clipdeck--h', verticalCount * 2 <= clips.length);
  }

  const fresh = reconcileClips($('clipsList'), cards);
  if (deck) reconcileClips(deck, tiles);
  STAGE_KEYS = cards.map(entry => entry.key);
  syncRanks(entries);
  // Порядок и состав могли измениться, а сцена держит ключ: пересобранная
  // карточка приходит скрытой, и показать её заново обязан именно этот вызов.
  syncStage();
  syncManage();
  // Клип показанного на графике момента мог только что появиться — кнопка
  // «Открыть клип» в строке подробностей узнаёт об этом здесь.
  syncMomentOpen();
  observeClipPlayers();
  // Оформление заголовка применяется сразу после вставки: до этого карточка
  // показывала бы умолчания профиля вместо выбранного оформления. Уже стоящим
  // карточкам оно применено при их появлении — повторять нечего.
  fresh.forEach(card => {
    applyTitlePreview(card);
    // Что вшито в файл — с первого появления карточки; пересобранная
    // карточка помнит прежнее (правки могли быть и не вшиты).
    const input = card.querySelector('.clip__title-input');
    if (input && !bakedDecor.has(input.dataset.clipId)) markBaked(card);
    // Заголовок, убранный крестиком, остаётся убранным и в новой разметке.
    syncTitleOff(card);
    applyColorPreview(card);
    // Вставка, выбранная для клипа раньше, видна в плеере сразу, а не после
    // открытия вкладки: «Вшить в MP4» вшил бы её, и человек должен это видеть.
    syncFootagePick(card);
    // A live run can replace this card while the footage catalog is loading.
    // The old request fills a detached panel; populate the current open card.
    if (card.dataset.clipKey === STAGE_KEY && STAGE_TAB === 'footage') {
      fillFootageGrid(card);
    }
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
  syncOpsMarks();

  if (dialog.open && !card) closeStage();
}

function openStage(key) {
  const dialog = $('clipStage');
  const card = stageCard(key);
  if (!dialog || !card) return;

  STAGE_KEY = key;
  // Карточки в стопке отрисованы заранее и помнят вкладку на момент отрисовки;
  // открытая сейчас обязана показать ту, на которой человек остановился.
  selectClipTab(card, STAGE_TAB);
  syncStage();
  // showModal даёт ловушку фокуса, Esc и inert для фона даром. Если его нет
  // (браузер старше поддержки <dialog>), окно открывается обычным блоком под
  // деком: не так удобно, но клип по-прежнему достижим.
  if (!dialog.open) {
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
  }
  placeClipToasts();

  // Кадр карточки до этого момента не запрашивался: внутри закрытого окна она
  // на экране не появляется, и наблюдатель до неё не доходит.
  const player = card.querySelector('.clip__player');
  if (player && player.preload === 'none') { player.preload = 'metadata'; player.load(); }
  // Кегль превью заголовка ведётся от измеренной ширины плеера, а измерить её
  // можно только после того, как карточка показана.
  applyTitlePreview(card);
  // Субтитры — поверх плеера этого клипа (и убираются с прошлого).
  applySubtitlePreview(card);
  const body = dialog.querySelector('.clips');
  if (body) body.scrollTop = 0;
}

function stopStagePlayer() {
  stopMusic();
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
  hideSubtitles();
  // Меню «Скачать» живёт, пока окно открыто.
  document.querySelectorAll('#clipsList .clip__dl-menu').forEach(menu => closeDownloadMenu(menu.closest('.clip')));
  placeClipToasts();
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
  // Вся плитка открывает клип, кроме панели действий — у неё своё
  // (handleClipManageClick).
  const tile = e.target.closest('.cliptile');
  if (!tile || e.target.closest('.cliptile__actions')) return;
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
  // На вкладках инспектора стрелки переводят фокус между ними
  // (handleClipTabKey), и перехватить их здесь значило бы открыть соседний клип.
  if (e.target.closest('input, textarea, select, video, .clip__tab, [role="slider"], [contenteditable=""], [contenteditable=true]')) return;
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

/* ---------------- Набор клипов: удаление ----------------
   План управления клипами, этап 2. Сервер удаляет навсегда
   (DELETE /api/jobs/{id}/clips/{ключ}); «передумать» живёт здесь: плитка
   исчезает сразу, а запрос уходит через DELETE_DELAY. «Отменить» в эти
   секунды не шлёт его вовсе — поэтому и закрытая до срока вкладка ничего не
   удаляет. */

/* Ключ клипа на сервере: uid, у прогонов до него — имя файла (jobs/clip_files). */
function clipServerKey(c) {
  return (c && (c.uid || c.clip)) || '';
}

function clipHidden(c) {
  const key = clipServerKey(c);
  if (!key || !CURRENT_JOB) return false;
  const pkey = CURRENT_JOB + ':' + key;
  return PENDING_DELETES.has(pkey) || GONE_CLIPS.has(pkey);
}

/* Удалять можно у сервиса, после конца прогона (итог прогона пишется
   целиком и вернул бы удалённое), не в слепом сравнении и только на главной:
   в окне из истории список прогона живёт в другом месте и не узнал бы об
   удалении. */
function manageAllowed() {
  return SERVICE_MODE && RUN_SETTLED && !RUN_COMPARISON && !!CURRENT_JOB && !!$('clipDeck');
}

function syncManage() {
  const on = manageAllowed();
  const deck = $('clipDeck');
  if (deck) {
    deck.classList.toggle('clipdeck--manage', on);
    deck.classList.toggle('clipdeck--replace', replaceAllowed());
  }
  const del = $('clipStageDelete');
  if (del) del.hidden = !on;
  const swap = $('clipStageReplace');
  if (swap) swap.hidden = !replaceAllowed();

  const bar = $('clipManageBar');
  if (bar) bar.hidden = !extendAllowed();
  const add = $('clipAddBtn');
  if (add) {
    // В «подряд» добавляются не «ещё моменты», а следующие части записи.
    const key = RUN_SEQUENTIAL ? 'js_clip_add_seq' : 'js_clip_add';
    add.setAttribute('data-i18n', key);
    add.textContent = tk(key, RUN_SEQUENTIAL ? '+ Следующие части' : '+ Ещё клип');
  }
  const pick = $('clipPickBtn');
  if (pick) pick.hidden = RUN_SEQUENTIAL;
  if (!extendAllowed() || RUN_SEQUENTIAL) closeMoments();
  syncOpsMarks();
}

/* Прогон закончился любым исходом: набор больше не пополняется. */
function settleRun(data) {
  RUN_SETTLED = true;
  RUN_COMPARISON = !!(data && data.comparison);
  RUN_SEQUENTIAL = !!(data && data.sequential);
  RUN_UNION = !!(data && data.ranking_groups && data.ranking_groups.mode === 'chat_ml_union');
  // Дорезка, начатая раньше (до перезагрузки страницы, в другой вкладке), —
  // её заготовки видны сразу, а сообщения о прошлых исходах не всплывают.
  adoptExtension(data && data.extension, false);
  syncManage();
  if (manageAllowed() && extensionBusy()) watchExtension();
}

/* Место клипа после удаления соседа. Нетронутые узлы пересобирает
   reconcileClips (место входит в подпись), а тронутые — с правкой названия,
   оформлением, прожигом — пересобирать нельзя: правка уехала бы вместе со
   старым DOM. Им переписывается ровно то, что про место. */
function syncRanks(entries) {
  const tr = currentTr();
  for (const entry of entries) {
    if (!entry.key) continue;
    const n = entry.rank + 1;
    const hero = entry.opts.hero !== undefined ? entry.opts.hero : entry.rank === 0;
    const srcName = entry.opts.source
      ? t(tr, 'js_rank_src_' + entry.opts.source, RANK_SRC[entry.opts.source]) : '';
    const rankLabel = (srcName ? srcName + ', ' : '') + `${t(tr, 'js_rank', 'Место')} ${n}`;

    const tile = stageTile(entry.key);
    if (tile && tile.dataset.rank !== String(n)) {
      tile.dataset.rank = String(n);
      const medal = tile.querySelector('.cliptile__rank');
      if (medal) medal.textContent = String(n);
      const name = tile.querySelector('.cliptile__name');
      const title = name ? name.textContent.trim() : '';
      const open = tile.querySelector('.cliptile__open');
      if (open) open.setAttribute('aria-label', t(tr, 'js_tile_open', 'Открыть: {rank}')
        .replace('{rank}', rankLabel) + (title ? `. ${title}` : ''));
      const del = tile.querySelector('.cliptile__act--delete');
      if (del) del.setAttribute('aria-label', t(tr, 'js_clip_delete_n', 'Удалить: {rank}')
        .replace('{rank}', rankLabel) + (title ? `. ${title}` : ''));
      const swap = tile.querySelector('.cliptile__act--replace');
      if (swap) swap.setAttribute('aria-label', t(tr, 'js_clip_replace_n', 'Заменить: {rank}')
        .replace('{rank}', rankLabel) + (title ? `. ${title}` : ''));
    }
    if (tile) {
      tile.classList.toggle('cliptile--top', hero);
      const medal = tile.querySelector('.cliptile__rank');
      if (medal) medal.classList.toggle('cliptile__rank--top', hero);
    }

    const card = stageCard(entry.key);
    if (!card) continue;
    if (card.dataset.rank !== String(n)) {
      card.dataset.rank = String(n);
      const rank = card.querySelector('.clip__rank');
      if (rank) {
        rank.textContent = '#' + n;
        rank.setAttribute('aria-label', rankLabel);
      }
    }
    card.classList.toggle('clip--hero', hero);
    const crown = card.querySelector('.clip__crown');
    if (!hero && crown) {
      const tags = crown.parentElement;
      crown.remove();
      if (tags && !tags.children.length) tags.remove();
    } else if (hero && !crown) {
      let tags = card.querySelector('.clip__tags');
      if (!tags) {
        const meta = card.querySelector('.clip__meta');
        if (!meta) continue;
        tags = document.createElement('div');
        tags.className = 'clip__tags';
        meta.after(tags);
      }
      const tag = document.createElement('span');
      tag.className = 'clip__tag clip__crown';
      tag.textContent = t(tr, 'js_top_moment', 'Сильнейший сигнал зрителей');
      tags.prepend(tag);
    }
  }
}

/* Всплывающие сообщения внизу экрана. Контейнер один на страницу и
   объявляется читалке: плитка исчезла, и сказать «клип удалён» больше негде. */
function clipToastBox() {
  let box = document.getElementById('clipToasts');
  if (!box) {
    box = document.createElement('div');
    box.id = 'clipToasts';
    box.className = 'cliptoasts';
    box.setAttribute('role', 'status');
    box.setAttribute('aria-live', 'polite');
    document.body.appendChild(box);
  }
  placeClipToasts();
  return box;
}

/* Окно клипа — модальный <dialog>: он рисуется поверх всей страницы, а всё
   вне его недоступно. Сообщение «Отменить», оставленное в body, оказалось бы
   под окном, и нажать его было бы нельзя. Поэтому контейнер живёт в окне,
   пока оно открыто, и возвращается в body, когда закрыто. */
function placeClipToasts() {
  const box = document.getElementById('clipToasts');
  if (!box) return;
  const dialog = $('clipStage');
  const host = dialog && dialog.open ? dialog : document.body;
  if (box.parentElement !== host) host.appendChild(box);
}

function showClipToast(text, { undoKey = '', error = false } = {}) {
  const tr = currentTr();
  const toast = document.createElement('div');
  toast.className = 'cliptoast' + (error ? ' cliptoast--error' : '');
  const label = document.createElement('span');
  label.className = 'cliptoast__text';
  label.textContent = text;
  toast.appendChild(label);
  if (undoKey) {
    const undo = document.createElement('button');
    undo.type = 'button';
    undo.className = 'cliptoast__undo';
    undo.dataset.undoKey = undoKey;
    undo.textContent = t(tr, 'js_undo', 'Отменить');
    toast.appendChild(undo);
    // Полоска убывает ровно за DELETE_DELAY: видно, сколько осталось передумать.
    const timer = document.createElement('span');
    timer.className = 'cliptoast__timer';
    timer.setAttribute('aria-hidden', 'true');
    timer.style.animationDuration = DELETE_DELAY + 'ms';
    toast.appendChild(timer);
  } else {
    setTimeout(() => toast.remove(), 6000);
  }
  clipToastBox().appendChild(toast);
  return toast;
}

/* Причина отказа — по коду сервера (jobs/clip_manage.ClipManageError). */
function deleteRefusalText(code) {
  const tr = currentTr();
  const known = {
    run_active: ['js_del_err_run_active', 'Дождитесь конца нарезки: пока она идёт, клипы удалять нельзя'],
    comparison: ['js_del_err_comparison', 'В слепом сравнении клипы не удаляются'],
    render_pending: ['js_del_err_render', 'Клип сейчас перерисовывается — удалите его, когда перерисовка закончится'],
    clip_busy: ['js_del_err_busy', 'Клип сейчас заменяется — удалите его, когда замена закончится'],
  };
  const [key, text] = known[code] || ['js_del_err', 'Клип не удалён. Попробуйте ещё раз.'];
  return t(tr, key, text);
}

/* Плитка, на которую перевести фокус, когда удаляемая исчезнет: следующая,
   а у последней — предыдущая. Иначе фокус клавиатуры падал бы в начало
   страницы вместе с исчезнувшей кнопкой. */
function neighbourTile(serverKey) {
  const tiles = Array.from(document.querySelectorAll('#clipDeck .cliptile[data-server-key]'));
  const at = tiles.findIndex(tile => tile.dataset.serverKey === serverKey);
  if (at < 0) return null;
  const rest = tile => tile.dataset.serverKey !== serverKey;
  return tiles.slice(at + 1).find(rest) || tiles.slice(0, at).reverse().find(rest) || null;
}

function focusTile(tile) {
  const open = tile && tile.querySelector('.cliptile__open');
  if (open) open.focus();
}

function requestClipDelete(serverKey, fromTile) {
  if (!serverKey || !manageAllowed()) return;
  const jobId = CURRENT_JOB;
  const pkey = jobId + ':' + serverKey;
  if (PENDING_DELETES.has(pkey) || GONE_CLIPS.has(pkey)) return;

  // Открытый на сцене клип уступает место следующему, а если клип последний —
  // окно закрывается: показывать в нём больше нечего.
  const dialog = $('clipStage');
  const open = stageCard(STAGE_KEY);
  if (dialog && dialog.open && open && open.dataset.serverKey === serverKey) {
    const at = STAGE_KEYS.indexOf(STAGE_KEY);
    const order = STAGE_KEYS.slice(at + 1).concat(STAGE_KEYS.slice(0, at));
    const next = order.find(key => {
      const card = stageCard(key);
      return card && card.dataset.serverKey !== serverKey;
    });
    stopStagePlayer();
    if (next) openStage(next);
    else closeStage();
  }

  // Соседа запоминаем ключом, а не узлом: у него сменится место, и
  // перерисовка заменит его плитку новой — старый узел уйдёт со страницы.
  const neighbour = fromTile ? neighbourTile(serverKey) : null;
  const neighbourKey = neighbour ? neighbour.dataset.serverKey : '';
  const tr = currentTr();
  const toast = showClipToast(t(tr, 'js_clip_deleted', 'Клип удалён'), { undoKey: pkey });
  const timer = setTimeout(() => commitClipDelete(pkey, jobId, serverKey), DELETE_DELAY);
  PENDING_DELETES.set(pkey, { timer, toast });
  renderClips(LAST_CLIPS, LAST_PARTIAL);
  if (neighbourKey) focusTile(tileOf(neighbourKey));
}

async function commitClipDelete(pkey, jobId, serverKey) {
  const pending = PENDING_DELETES.get(pkey);
  if (!pending) return;   // успели отменить
  let res = null;
  try {
    res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/clips/${encodeURIComponent(serverKey)}`,
                      { method: 'DELETE' });
  } catch (e) {
    console.error('Clip delete failed', e);
  }
  PENDING_DELETES.delete(pkey);
  pending.toast.remove();
  const here = jobId === CURRENT_JOB;

  // 404 — клипа на сервере уже нет (удалён из другой вкладки): цель достигнута.
  if (res && (res.status === 204 || res.status === 404)) {
    GONE_CLIPS.add(pkey);
    if (here) {
      LAST_CLIPS = LAST_CLIPS.filter(c => clipServerKey(c) !== serverKey);
      renderClips(LAST_CLIPS, LAST_PARTIAL);
    }
    return;
  }

  // Не удалён — клип возвращается на место, а причина — в сообщении.
  if (here) renderClips(LAST_CLIPS, LAST_PARTIAL);
  if (res && res.status === 401) { askToSignIn(); return; }
  let code = '';
  try { code = ((await res.json()).detail || {}).code || ''; } catch { code = ''; }
  showClipToast(deleteRefusalText(code), { error: true });
}

function undoClipDelete(pkey) {
  const pending = PENDING_DELETES.get(pkey);
  if (!pending) return;
  clearTimeout(pending.timer);
  PENDING_DELETES.delete(pkey);
  pending.toast.remove();
  const sep = pkey.indexOf(':');
  const jobId = pkey.slice(0, sep);
  if (jobId !== CURRENT_JOB) return;
  renderClips(LAST_CLIPS, LAST_PARTIAL);
  // Фокус был на «Отменить», а она исчезла — он возвращается к клипу.
  focusTile(tileOf(pkey.slice(sep + 1)));
}

function tileOf(serverKey) {
  return Array.from(document.querySelectorAll('#clipDeck .cliptile[data-server-key]'))
    .find(tile => tile.dataset.serverKey === serverKey) || null;
}

/* ---------------- Дорезка и замена ----------------
   Нажатие отправляет операцию, сервер отвечает 202 и режет в очереди видеокарты
   (jobs/extend.py). Дальше страница опрашивает прогон, пока у его дорезки есть
   несделанные операции: заготовка добавления сменяется клипом, пометка
   «Заменяю…» снимается, когда новый клип встал на место старого. */

/* Два топа — один пул в двух порядках: добавленный клип не вписать ни в
   один из них. Поэтому там набор только уменьшается. */
function extendAllowed() {
  return manageAllowed() && !RUN_UNION;
}

/* «Подряд» — части записи по порядку, заменить часть другой нечем. */
function replaceAllowed() {
  return extendAllowed() && !RUN_SEQUENTIAL;
}

function extensionActive(ext) {
  return !!ext && (ext.status === 'queued' || ext.status === 'running');
}

function openOps() {
  return ((EXTENSION && EXTENSION.ops) || [])
    .filter(op => op.state === 'pending' || op.state === 'working');
}

function extensionBusy() {
  return extensionActive(EXTENSION) || openOps().length > 0;
}

function replacingTargets() {
  return new Set(openOps().filter(op => op.op === 'replace').map(op => op.target));
}

/* Принять дорезку из ответа сервера. Возвращает операции, которые с прошлого
   раза закончились, — о них говорится сообщением. announce=false — первое
   знакомство с прогоном: исходы, случившиеся без этой вкладки, не новость. */
function adoptExtension(ext, announce) {
  const now = Date.now();
  const server = (ext && ext.ops) || [];
  const ids = new Set(server.map(op => op.id));
  // Операция принята (202), а опрос, ушедший до приёма, её ещё не знает:
  // без удержания заготовка мигнула бы и пропала до следующего опроса.
  const held = ((EXTENSION && EXTENSION.ops) || [])
    .filter(op => op.local && !ids.has(op.id) && now - op.local < LOCAL_OP_HOLD);
  const done = [];
  const failed = [];
  for (const op of server) {
    const prev = OP_STATES.get(op.id);
    if (announce && prev && prev !== op.state) {
      if (op.state === 'done') done.push(op);
      else if (op.state === 'failed') failed.push(op);
    }
    OP_STATES.set(op.id, op.state);
  }
  EXTENSION = ext || held.length
    ? Object.assign({ status: 'queued' }, ext || {}, { ops: server.concat(held) })
    : null;
  return { done, failed };
}

function announceOps({ done, failed }) {
  const tr = currentTr();
  if (failed.length) {
    // Причину пишет сервер, по-русски: на других языках её заменяет общая
    // фраза, а не русский текст посреди перевода.
    const reason = failed[0].error && (localStorage.getItem('ui_lang') || 'ru') === 'ru'
      ? ' ' + failed[0].error : '';
    const text = failed.length > 1
      ? t(tr, 'js_ops_failed_n', 'Не получилось клипов: {n}.').replace('{n}', failed.length)
      : failed[0].op === 'replace'
        ? t(tr, 'js_ops_failed_replace', 'Клип не заменён.')
        : t(tr, 'js_ops_failed_add', 'Новый клип не получился.');
    showClipToast(text + reason, { error: true });
  }
  if (done.length) {
    showClipToast(done.length > 1
      ? t(tr, 'js_ops_done_n', 'Готово клипов: {n}').replace('{n}', done.length)
      : done[0].op === 'replace'
        ? t(tr, 'js_ops_done_replace', 'Клип заменён')
        : t(tr, 'js_ops_done_add', 'Новый клип готов'));
  }
}

/* Заготовки добавлений в конце колоды. Ключ — id операции: клип придёт с
   другим ключом (uid), и заготовка уйдёт сама, когда операция станет done. */
function pendingTiles(tr, clips) {
  if (!manageAllowed()) return [];
  const vertical = clips.filter(c => c.vertical_url || isNativeVertical(c)).length * 2 > clips.length;
  return openOps().filter(op => op.op === 'add').map(op => {
    const working = op.state === 'working';
    const label = working ? t(tr, 'js_clip_cutting', 'Режу клип…')
                          : t(tr, 'js_clip_queued', 'Ждёт очереди…');
    return {
      key: 'op-' + op.id,
      sig: 'op|' + op.state,
      html: `<div class="cliptile cliptile--pending${working ? ' is-working' : ''}"
          data-clip-key="op-${esc(op.id)}" aria-busy="true">
          <span class="cliptile__frame cliptile__frame--${vertical ? 'v' : 'h'}">
            <span class="cliptile__spinner" aria-hidden="true"></span>
          </span>
          <span class="cliptile__body">
            <span class="cliptile__name">${esc(label)}</span>
          </span>
        </div>`,
    };
  });
}

/* Пометка «Заменяю…» и выключенные кнопки у клипа, который заменяется. Не в
   разметке плитки: тронутые плитки не пересобираются, а пометка обязана
   появиться и сняться у любой. */
function syncOpsMarks() {
  const tr = currentTr();
  const busy = manageAllowed() ? replacingTargets() : new Set();
  document.querySelectorAll('#clipDeck .cliptile[data-server-key]').forEach(tile => {
    const on = busy.has(tile.dataset.serverKey);
    tile.classList.toggle('cliptile--replacing', on);
    tile.querySelectorAll('.cliptile__act').forEach(btn => { btn.disabled = on; });
    let mark = tile.querySelector('.cliptile__mark--busy');
    if (on && !mark) {
      const body = tile.querySelector('.cliptile__body');
      if (body) {
        mark = document.createElement('span');
        mark.className = 'cliptile__mark cliptile__mark--busy';
        mark.textContent = t(tr, 'js_clip_replacing', 'Заменяю…');
        body.appendChild(mark);
      }
    } else if (!on && mark) {
      mark.remove();
    }
  });
  const card = stageCard(STAGE_KEY);
  const busyCard = !!card && busy.has(card.dataset.serverKey);
  ['clipStageDelete', 'clipStageReplace'].forEach(id => {
    const btn = $(id);
    if (btn) btn.disabled = busyCard;
  });
}

/* Отказ сервера — словами: коды jobs/extend.request_ops и лимиты тарифа. */
function clipOpsRefusal(status, detail) {
  const tr = currentTr();
  const d = detail && typeof detail === 'object' ? detail : {};
  if (d.code === 'plan_clips') {
    return t(tr, 'js_ops_err_plan_clips', 'По тарифу в прогоне может быть до {n} клипов.')
      .replace('{n}', d.allowed);
  }
  if (d.code === 'plan_clip_ops') {
    return t(tr, 'js_ops_err_plan_ops', 'По тарифу в прогоне до {n} замен и добавлений — они закончились.')
      .replace('{n}', d.allowed);
  }
  if (status === 402) return quotaRefusal(d);
  if (status === 429) return t(tr, 'js_ops_err_rate', 'Слишком часто — попробуйте через несколько минут.');
  if (typeof detail === 'string') {
    const text = errorText(tk, detail);
    if (text) return text;
  }
  const known = {
    run_active: ['js_ops_err_run_active', 'Дождитесь конца нарезки — потом можно дорезать.'],
    busy: ['js_ops_err_busy', 'Сейчас идёт другая нарезка — дорежем, когда она закончится.'],
    comparison: ['js_ops_err_comparison', 'В слепом сравнении набор клипов не меняется.'],
    union: ['js_ops_err_union', 'В режиме двух топов клипы можно только удалять.'],
    sequential_replace: ['js_ops_err_sequential', 'В режиме «подряд» части не заменяются — дорежьте следующие.'],
    clip_not_found: ['js_ops_err_not_found', 'Клип не найден — возможно, он уже удалён.'],
    run_expired: ['js_ops_err_expired', 'Срок хранения файлов прогона истёк.'],
    clip_busy: ['js_ops_err_clip_busy', 'Этот клип уже заменяется.'],
    moment_unavailable: ['js_ops_err_moment', 'Этот момент уже занят — выберите другой.'],
    queue: ['js_ops_err_queue', 'Очередь недоступна — попробуйте чуть позже.'],
  };
  const [key, text] = known[d.code] || ['js_ops_err', 'Не получилось — попробуйте ещё раз.'];
  return t(tr, key, text);
}

/* Один ключ на один точный запрос. Если ответ потерялся, запись остаётся в
   sessionStorage и после перезагрузки тот же путь с тем же телом повторяется
   с тем же ключом; сервер вернёт уже принятые операции. */
function clipOpsAttemptKey(jobId, path, body) {
  const bodyText = JSON.stringify(body);
  const slot = 'peakclip:clip-op:' + encodeURIComponent(
    JSON.stringify([jobId, path, bodyText]));
  const now = Date.now();
  try {
    const stored = JSON.parse(sessionStorage.getItem(slot) || 'null');
    if (stored && stored.key && now - stored.createdAt < 24 * 60 * 60 * 1000) {
      return { key: stored.key, slot, bodyText };
    }
    sessionStorage.removeItem(slot);
  } catch { /* хранилище браузера недоступно — ключ живёт на время вызова */ }
  const key = window.crypto && window.crypto.randomUUID
    ? window.crypto.randomUUID()
    : `${now}-${Math.random().toString(16).slice(2)}`;
  try { sessionStorage.setItem(slot, JSON.stringify({ key, createdAt: now })); }
  catch { /* запрос всё равно можно отправить; повтор в этой вкладке создаст ключ заново */ }
  return { key, slot, bodyText };
}

/* Отправить операцию. Возвращает ответ 202 или null — отказ уже объяснён
   сообщением. */
async function requestClipOps(path, body) {
  if (!extendAllowed()) return null;
  const jobId = CURRENT_JOB;
  const attempt = clipOpsAttemptKey(jobId, path, body);
  let res = null;
  try {
    res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}${path}`, {
      method: 'POST',
      // devHeaders — режим разработчика: сервер снимет лимиты, если разрешено.
      headers: Object.assign({ 'Content-Type': 'application/json',
                               'Idempotency-Key': attempt.key }, devHeaders()),
      body: attempt.bodyText,
    });
  } catch (e) {
    console.error('Clip operation request failed', e);
  }
  if (res && res.status === 401) {
    try { sessionStorage.removeItem(attempt.slot); } catch { /* ignored */ }
    askToSignIn();
    return null;
  }
  let data = null;
  try { data = res ? await res.json() : null; } catch { data = null; }
  if (!res || res.status !== 202 || !data) {
    // Transport errors and 5xx can hide a committed request. Keep the same key
    // so an explicit retry is a replay; ordinary 4xx responses did not commit.
    if (res && res.status < 500 && data) {
      try { sessionStorage.removeItem(attempt.slot); } catch { /* ignored */ }
    }
    showClipToast(clipOpsRefusal(res ? res.status : 0, data && data.detail), { error: true });
    return null;
  }
  try { sessionStorage.removeItem(attempt.slot); } catch { /* ignored */ }
  if (jobId !== CURRENT_JOB) return data;

  const now = Date.now();
  const currentOps = (EXTENSION && EXTENSION.ops) || [];
  const seen = new Set(currentOps.map(op => op.id));
  const fresh = (data.ops || []).filter(op => !seen.has(op.id))
    .map(op => Object.assign({}, op, { local: now }));
  fresh.forEach(op => OP_STATES.set(op.id, op.state));
  EXTENSION = {
    id: data.extension_id,
    status: extensionActive(EXTENSION) ? EXTENSION.status : 'queued',
    ops: currentOps.concat(fresh),
  };
  EXT_SEEN = '';
  renderClips(LAST_CLIPS, LAST_PARTIAL);
  watchExtension();
  return data;
}

async function requestClipAdd(button) {
  const field = $('clipAddCount');
  const count = Math.max(1, Math.min(20, parseInt(field ? field.value : '1', 10) || 1));
  if (button) button.disabled = true;
  try {
    const data = await requestClipOps('/clips', { count });
    if (data) {
      const tr = currentTr();
      showClipToast(t(tr, 'js_ops_added', 'Режу — новые клипы появятся в конце колоды'));
    }
  } finally {
    if (button) button.disabled = false;
  }
}

async function requestClipReplace(serverKey, candidateId = null) {
  if (!serverKey || !replaceAllowed()) return null;
  if (replacingTargets().has(serverKey) || clipHidden({ uid: serverKey })) return null;
  const data = await requestClipOps('/clips/' + encodeURIComponent(serverKey) + '/replace',
                                    candidateId ? { candidate_id: candidateId } : {});
  if (data) {
    const tr = currentTr();
    showClipToast(t(tr, 'js_ops_replacing', 'Режу замену — старый клип останется, пока новый не готов'));
  }
  return data;
}

function watchExtension() {
  if (EXT_POLLER || !CURRENT_JOB) return;
  const jobId = CURRENT_JOB;
  EXT_POLLER = setInterval(() => pollExtension(jobId), EXT_POLL_MS);
}

function stopExtensionWatch() {
  if (EXT_POLLER) clearInterval(EXT_POLLER);
  EXT_POLLER = null;
}

async function pollExtension(jobId) {
  if (jobId !== CURRENT_JOB) { stopExtensionWatch(); return; }
  // Медленный ответ не обгоняется следующим: старый набор поверх нового
  // вернул бы заменённый клип на секунду.
  if (EXT_POLL_BUSY) return;
  EXT_POLL_BUSY = true;
  try {
    const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}?log_from=${LOG_AT}`);
    if (res.status === 401) { stopExtensionWatch(); askToSignIn(); return; }
    if (res.status === 404) { stopExtensionWatch(); return; }
    if (!res.ok) return;   // одиночный сбой — следующий опрос
    const data = await res.json();
    if (jobId === CURRENT_JOB) applyRunUpdate(data);
  } catch {
    // Сеть моргнула — следующий опрос.
  } finally {
    EXT_POLL_BUSY = false;
  }
}

/* Ответ опроса: набор и дорезка. Набор рисуется заново, только если что-то
   поменялось, — reconcileClips бережёт узлы, но и ему незачем работать раз в
   две секунды впустую. */
function applyRunUpdate(data) {
  const clips = data.clips || [];
  const ext = data.extension;
  const news = adoptExtension(ext, true);
  const sig = JSON.stringify([
    clips.map(c => clipServerKey(c) + '|' + clipSignature(c)),
    (EXTENSION && EXTENSION.ops || []).map(op => op.id + ':' + op.state),
  ]);
  if (sig !== EXT_SEEN || news.done.length || news.failed.length) {
    EXT_SEEN = sig;
    // Окно открыто на клипе, который только что заменили: оно переходит на
    // замену, а не закрывается от того, что открытая карточка исчезла.
    const dialog = $('clipStage');
    const open = dialog && dialog.open ? stageCard(STAGE_KEY) : null;
    let follow = null;
    if (open) {
      const op = news.done.find(o => o.op === 'replace' && o.target === open.dataset.serverKey);
      const at = op ? clips.findIndex(c => c.uid === op.result_uid) : -1;
      if (at >= 0) { follow = clipDomKey(clips[at], at); STAGE_KEY = follow; }
    }
    renderClips(clips, false);
    if (follow) openStage(follow);
    announceOps(news);
    if (MOMENTS_LIST && (news.done.length || news.failed.length)) loadMoments();
  }
  if (!extensionBusy()) stopExtensionWatch();
}

/* ---------------- Панель «Выбрать момент» ----------------
   Свободные моменты прогона (GET /api/jobs/{id}/moments): время, сила,
   несколько сообщений чата. Из неё момент добавляется в конец набора или
   ставится вместо выбранного клипа. */
let MOMENTS_LIST = null;
let MOMENTS_TOKEN = 0;

function closeMoments() {
  MOMENTS_TOKEN++;
  MOMENTS_LIST = null;
  const box = $('clipMoments');
  if (box && !box.hidden) { box.hidden = true; box.innerHTML = ''; }
  const btn = $('clipPickBtn');
  if (btn) btn.setAttribute('aria-expanded', 'false');
}

function toggleMoments() {
  const box = $('clipMoments');
  if (!box) return;
  if (!box.hidden) { closeMoments(); return; }
  box.hidden = false;
  const btn = $('clipPickBtn');
  if (btn) btn.setAttribute('aria-expanded', 'true');
  loadMoments();
}

async function loadMoments() {
  const box = $('clipMoments');
  if (!box || box.hidden) return;
  const tr = currentTr();
  const token = ++MOMENTS_TOKEN;
  const jobId = CURRENT_JOB;
  if (!MOMENTS_LIST) {
    box.innerHTML = `<p class="clipmoments__note">${
      esc(t(tr, 'js_moments_loading', 'Загружаю моменты…'))}</p>`;
  }
  let data = null;
  let status = 0;
  try {
    const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/moments`);
    status = res.status;
    if (res.ok) data = await res.json();
  } catch {
    data = null;
  }
  if (token !== MOMENTS_TOKEN || jobId !== CURRENT_JOB) return;
  if (status === 401) { closeMoments(); askToSignIn(); return; }
  if (!data) {
    box.innerHTML = `<p class="clipmoments__note clipmoments__note--error">${
      esc(t(tr, 'js_moments_err', 'Не удалось загрузить моменты. Попробуйте ещё раз.'))}</p>`;
    return;
  }
  renderMomentList(data.moments || []);
}

/* Клипы, вместо которых можно поставить момент: видимые и не занятые заменой. */
function replaceChoices(tr) {
  const busy = replacingTargets();
  return LAST_CLIPS.filter(c => !clipHidden(c))
    .map((c, i) => ({ key: clipServerKey(c), label: `${i + 1}. ${c.title || c.clip || ''}` }))
    .filter(choice => choice.key && !busy.has(choice.key))
    .map(choice => `<option value="${esc(choice.key)}">${esc(choice.label)}</option>`)
    .join('');
}

function momentRow(m, tr, top, choices) {
  const when = clock(m.event_seconds != null ? m.event_seconds : m.time);
  const share = Math.round(Math.max(0, Math.min(1, (Number(m.strength) || 0) / top)) * 100);
  const facts = [];
  if (m.part_number != null) {
    facts.push(t(tr, 'js_moment_part', 'Часть {n}').replace('{n}', m.part_number));
  }
  if (m.chapter_title) facts.push(m.chapter_title);
  if (m.clip_start != null && m.clip_end != null) {
    facts.push(`${Math.round(m.clip_end - m.clip_start)} ${t(tr, 'js_sec', 'с')}`);
  }
  if (m.widened) facts.push(t(tr, 'js_clip_weak', 'Момент слабее'));
  const chat = (m.chat || []).slice(0, 3).map(line => `<li>${esc(line)}</li>`).join('');
  const strength = t(tr, 'js_moment_strength', 'Сила: {n}%').replace('{n}', share);
  const replace = choices ? `
      <select class="clipmoment__target" aria-label="${esc(t(tr, 'js_moment_target', 'Какой клип заменить'))}">
        <option value="">${esc(t(tr, 'js_moment_instead', 'Поставить вместо…'))}</option>
        ${choices}
      </select>
      <button type="button" class="clipmoment__replace">${esc(t(tr, 'js_moment_replace', 'Заменить'))}</button>` : '';
  return `<li class="clipmoment" data-candidate-id="${esc(m.candidate_id)}">
      <div class="clipmoment__top">
        <span class="clipmoment__time">${esc(when)}</span>
        <span class="clipmoment__strength" role="img" aria-label="${esc(strength)}" title="${esc(strength)}">
          <span class="clipmoment__bar" style="width:${share}%"></span>
        </span>
        ${facts.map(f => `<span class="clipmoment__fact">${esc(f)}</span>`).join('')}
      </div>
      ${chat ? `<ul class="clipmoment__chat">${chat}</ul>` : ''}
      <div class="clipmoment__actions">
        <button type="button" class="clipmoment__add">${esc(t(tr, 'js_moment_add', 'Добавить'))}</button>
        ${replace}
      </div>
    </li>`;
}

function renderMomentList(list) {
  const box = $('clipMoments');
  if (!box) return;
  MOMENTS_LIST = list;
  const tr = currentTr();
  const head = `<div class="clipmoments__head">
      <h3 class="clipmoments__title">${esc(t(tr, 'js_moments_title', 'Свободные моменты'))}</h3>
      <button type="button" class="clipmoments__close"
              aria-label="${esc(t(tr, 'js_moments_close', 'Закрыть'))}">×</button>
    </div>`;
  if (!list.length) {
    box.innerHTML = head + `<p class="clipmoments__note">${esc(t(tr, 'js_moments_empty',
      'Свободных моментов не осталось. «+ Ещё клип» поищет новые — они будут слабее.'))}</p>`;
    return;
  }
  const top = Math.max(...list.map(m => Number(m.strength) || 0)) || 1;
  const choices = replaceAllowed() ? replaceChoices(tr) : '';
  box.innerHTML = head +
    `<p class="clipmoments__note">${esc(t(tr, 'js_moments_note',
      'Моменты прогона, которых нет в наборе, — от сильных к слабым. Клип режется около минуты.'))}</p>
    <ol class="clipmoments__list">${list.map(m => momentRow(m, tr, top, choices)).join('')}</ol>`;
}

async function pickMoment(button, kind) {
  const row = button.closest('.clipmoment');
  if (!row) return;
  const candidate = row.dataset.candidateId;
  let target = '';
  if (kind === 'replace') {
    const field = row.querySelector('.clipmoment__target');
    target = field ? field.value : '';
    if (!target) { if (field) field.focus(); return; }
  }
  const controls = Array.from(row.querySelectorAll('button, select'));
  controls.forEach(el => { el.disabled = true; });
  const data = kind === 'replace'
    ? await requestClipReplace(target, candidate)
    : await requestClipOps('/clips', { candidate_id: candidate });
  if (data && kind === 'add') {
    showClipToast(t(currentTr(), 'js_ops_added', 'Режу — новые клипы появятся в конце колоды'));
  }
  if (data && MOMENTS_LIST) {
    renderMomentList(MOMENTS_LIST.filter(m => String(m.candidate_id) !== candidate));
  } else {
    controls.forEach(el => { el.disabled = false; });
  }
}

function handleClipManageClick(e) {
  const undo = e.target.closest('.cliptoast__undo');
  if (undo) { undoClipDelete(undo.dataset.undoKey); return; }
  const del = e.target.closest('.cliptile__act--delete');
  if (del) {
    const tile = del.closest('.cliptile');
    if (tile) requestClipDelete(tile.dataset.serverKey, true);
    return;
  }
  if (e.target.closest('#clipStageDelete')) {
    const card = stageCard(STAGE_KEY);
    if (card) requestClipDelete(card.dataset.serverKey, false);
    return;
  }
  const swap = e.target.closest('.cliptile__act--replace');
  if (swap) {
    const tile = swap.closest('.cliptile');
    if (tile) requestClipReplace(tile.dataset.serverKey);
    return;
  }
  if (e.target.closest('#clipStageReplace')) {
    const card = stageCard(STAGE_KEY);
    if (card) requestClipReplace(card.dataset.serverKey);
    return;
  }
  const add = e.target.closest('#clipAddBtn');
  if (add) { requestClipAdd(add); return; }
  if (e.target.closest('#clipPickBtn')) { toggleMoments(); return; }
  if (e.target.closest('.clipmoments__close')) {
    closeMoments();
    const pick = $('clipPickBtn');
    if (pick) pick.focus();
    return;
  }
  const momentAdd = e.target.closest('.clipmoment__add');
  if (momentAdd) { pickMoment(momentAdd, 'add'); return; }
  const momentReplace = e.target.closest('.clipmoment__replace');
  if (momentReplace) pickMoment(momentReplace, 'replace');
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
    const own = initial && typeof initial === 'object' ? { ...initial } : {};
    // Клип уже прожгли без заголовка — сервер вернул режим off. В общее
    // оформление он не попадает (иначе разошёлся бы по всем карточкам),
    // а становится пометкой этого клипа.
    if (own.mode === 'off') {
      titleOff.add(domKey);
      delete own.mode;
    }
    titleStyles.set(domKey, Object.assign(base, recallStyle() || {}, own));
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

/* Потолок «Держится в кадре» — длина самого клипа: заголовок может провисеть
   весь ролик. Длина неизвестна — прежние 8 с. Шаг ползунка 0.5, поэтому
   длина округляется вверх; лишнюю долю секунды сервер срежет по концу клипа. */
function titleDurationBounds(clipSeconds) {
  const bounds = knobBounds('duration', 0.5, 8);
  const length = Number(clipSeconds);
  const max = Number.isFinite(length) && length > bounds.min
    ? Math.min(bounds.max, Math.ceil(length * 2) / 2)
    : Math.min(bounds.max, 8);
  return { min: bounds.min, max };
}

function titleStyleControls(domKey, styleId, tr, initial = null, clipSeconds = null) {
  const values = titleStyleState(domKey, styleId, initial);
  if (!values) return '';   // сервер не ответил — карточка просто без ручек
  const size = knobBounds('size', 0.6, 1.8);
  const outline = knobBounds('outline', 0, 16);
  const shadow = knobBounds('shadow', 0, 16);
  const duration = titleDurationBounds(clipSeconds);
  const radius = knobBounds('plate_radius', 0, 48);
  const positions = [
    ['top', t(tr, 'js_title_pos_top', 'Сверху')],
    ['center', t(tr, 'js_title_pos_center', 'Центр')],
    ['bottom', t(tr, 'js_title_pos_bottom', 'Снизу')],
  ];

  // Одиннадцать ручек разложены на четыре подгруппы по вопросу, на который
  // они отвечают: как выглядят буквы, что под ними, когда и где заголовок
  // виден, и готовые наборы. Раньше все лежали одной сеткой, и сетка сама
  // перескакивала с двух колонок на четыре по ширине окна.
  const sec = t(tr, 'js_sec', 'с');
  return `<div class="clip__style" data-clip-id="${esc(domKey)}">
      <div class="clip__title-offnote" role="status" ${titleOff.has(domKey) ? '' : 'hidden'}>
        <span>${t(tr, 'js_title_off_note', 'Заголовок убран: в видео его не будет. Название клипа останется.')}</span>
        <button type="button" class="clip__ghost" data-title-return>${t(tr, 'js_title_return', 'Вернуть')}</button>
      </div>
      <div class="clip__panel-head">
        <p class="clip__panel-hint">${t(tr, 'js_title_shared',
          'Одно оформление на все клипы прогона.')}</p>
        <button type="button" class="clip__panel-reset clip__title-reset">
          ${t(tr, 'js_title_reset', 'Вернуть как в профиле')}
        </button>
      </div>

      <fieldset class="clip__group">
        <legend class="clip__group-name">${t(tr, 'js_group_text', 'Текст')}</legend>
        <div class="clip__grid">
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
        </div>
      </fieldset>

      <fieldset class="clip__group clip__group--plate">
        <legend class="clip__group-name">${t(tr, 'js_group_plate', 'Подложка')}</legend>
        <label class="clip__switch">
          <input type="checkbox" class="vh" data-knob="plate" ${values.plate ? 'checked' : ''}>
          <i aria-hidden="true"></i>
          <span>${t(tr, 'js_title_plate', 'Подложка под текстом')}</span>
        </label>
        <div class="clip__grid clip__plate-knobs">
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
        </div>
      </fieldset>

      <fieldset class="clip__group">
        <legend class="clip__group-name">${t(tr, 'js_group_show', 'Показ')}</legend>
        <div class="clip__grid">
          <div class="clip__knob">
            <span id="clipmode-${esc(domKey)}">${t(tr, 'js_title_mode', 'Режим заголовка')}</span>
            <div class="clip__seg clip__mode" role="group" aria-labelledby="clipmode-${esc(domKey)}">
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
          <div class="clip__knob">
            <span id="clippos-${esc(domKey)}">${t(tr, 'js_title_position', 'Положение в кадре')}</span>
            <div class="clip__seg clip__pos" role="group" aria-labelledby="clippos-${esc(domKey)}">
              ${positions.map(([id, label]) => `<button type="button" data-pos="${id}"
                  aria-pressed="${values.position === id}">${esc(label)}</button>`).join('')}
            </div>
          </div>
          <label class="clip__knob clip__knob--wide">
            <span>${t(tr, 'js_title_duration', 'Держится в кадре')}
                  <b data-out="duration">${Math.min(values.duration, duration.max).toFixed(1)} ${sec}</b></span>
            <input type="range" data-knob="duration" min="${duration.min}" max="${duration.max}" step="0.5"
                   value="${values.duration}" ${values.mode === 'static' ? 'disabled' : ''}>
          </label>
        </div>
      </fieldset>

      <fieldset class="clip__group clip__presets">
        <legend class="clip__group-name">${t(tr, 'js_title_presets', 'Пресеты оформления')}</legend>
        <div class="clip__preset-list">${presetChips(tr)}</div>
        <div class="clip__preset-save">
          <input type="text" class="clip__preset-name" maxlength="40"
                 placeholder="${esc(t(tr, 'js_title_preset_name', 'Название пресета'))}"
                 aria-label="${esc(t(tr, 'js_title_preset_name', 'Название пресета'))}">
          <button type="button" class="clip__ghost clip__preset-save-btn">
            ${t(tr, 'js_title_preset_save', 'Сохранить как пресет')}
          </button>
        </div>
      </fieldset>
    </div>`;
}

/* Кнопки сохранённых пресетов. Пересобираются во всех карточках разом, когда
   пресет добавили или удалили (refreshPresetLists). */
function presetChips(tr) {
  const presets = listPresets();
  if (!presets.length) {
    return `<p class="clip__preset-empty">${t(tr, 'js_title_presets_empty',
      'Пока пусто: настройте заголовок и сохраните его под именем.')}</p>`;
  }
  return presets.map(p => `<span class="clip__preset">
      <button type="button" class="clip__preset-apply" data-preset="${esc(p.id)}"
              title="${esc(t(tr, 'js_title_preset_apply', 'Применить ко всем клипам'))}">
        <i class="clip__style-swatch" style="background:${esc(p.values.colour || '#ffffff')}"
           aria-hidden="true"></i>${esc(p.name)}
      </button>
      <button type="button" class="clip__preset-del" data-preset="${esc(p.id)}"
              aria-label="${esc(t(tr, 'js_title_preset_delete', 'Удалить пресет'))} ${esc(p.name)}">×</button>
    </span>`).join('');
}

function refreshPresetLists() {
  const html = presetChips(currentTr());
  document.querySelectorAll('.clip__preset-list').forEach(list => { list.innerHTML = html; });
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
  return `<div class="clip__style clip__color" data-clip-id="${esc(domKey)}">
      <div class="clip__panel-head">
        <p class="clip__panel-hint">${t(tr, 'js_color_hint',
          'Своя настройка у каждого клипа. В файл попадает вместе с заголовком.')}</p>
        <button type="button" class="clip__panel-reset clip__color-reset">
          ${t(tr, 'js_color_reset', 'Сбросить цветокор')}
        </button>
      </div>
      <div class="clip__grid">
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
      </div>
    </div>`;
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

/* Названия режимов — одни на панель «Кадр 9:16» и на сводку на её кнопке. */
function framingModeLabels(tr) {
  return {
    auto: t(tr, 'js_framing_mode_auto', 'Автоматически'),
    smart: t(tr, 'js_framing_mode_smart', 'Следить за действием'),
    asd: t(tr, 'js_framing_mode_asd', 'По говорящему'),
    blur: t(tr, 'js_framing_mode_blur', 'Полный кадр с размытием'),
    layout: t(tr, 'js_framing_mode_layout', 'Вебка + экран'),
    manual: t(tr, 'js_framing_mode_manual', 'Ручная рамка'),
  };
}

function framingControls(domKey, c, tr) {
  const fState = framingState(domKey, c);
  const currentMode = fState.mode || 'auto';
  const wideUrl = mediaUrl(c.url);
  const cleanWideUrl = wideUrl.replace('.mp4', '.clean.mp4');

  const modeLabels = framingModeLabels(tr);

  const isManual = currentMode === 'manual';
  const crop = fState.manual_crop || { x: 0.3418, y: 0.0, width: 0.3164, height: 1.0 };
  const locked = fState.aspect_locked !== false;

  // Режимы названы словами. Коды (smart, asd…) и эмодзи-значки на кнопках
  // были языком разработчика; код остаётся видимым только в режиме DEV.
  return `
    <div class="clip__style clip__framing" data-clip-id="${esc(domKey)}">
      <div class="clip__panel-head">
        <p class="clip__panel-hint">${t(tr, 'js_framing_hint',
          'Как вертикальная версия кадрирует исходник. Меняется после перерендера.')}</p>
        <span class="clip__framing-current-badge dev-only" data-framing-badge="1">${esc(currentMode)}</span>
      </div>
      <div class="clip__framing-body">
        <div class="clip__framing-modes" role="group" aria-label="${t(tr, 'js_framing_title', 'Кадрирование 9:16')}">
          ${Object.entries(modeLabels).map(([mKey, mLabel]) => `
            <button type="button" class="clip__framing-mode-btn${mKey === currentMode ? ' is-active' : ''}"
                    aria-pressed="${mKey === currentMode}"
                    data-mode="${esc(mKey)}" data-clip-id="${esc(domKey)}">
              <span class="clip__framing-mode-name">${esc(mLabel)}</span>
              <span class="clip__framing-mode-code dev-only">${esc(mKey)}</span>
            </button>
          `).join('')}
        </div>

        <div class="clip__crop-editor${isManual ? '' : ' hidden'}" data-clip-id="${esc(domKey)}">
          <div class="clip__crop-editor-header">
            <span class="clip__crop-hint">${t(tr, 'js_crop_hint', 'Перетащите рамку и потяните за углы, чтобы выбрать область.')}</span>
            <div class="clip__crop-tools">
              <button type="button" class="clip__ghost clip__crop-lock${locked ? ' is-active' : ''}"
                      aria-pressed="${locked}" data-clip-id="${esc(domKey)}">
                ${locked ? t(tr, 'js_crop_lock_on', 'Пропорция 9:16') : t(tr, 'js_crop_lock_off', 'Свободная рамка')}
              </button>
              <button type="button" class="clip__ghost clip__crop-center" data-clip-id="${esc(domKey)}">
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
            <span class="clip__crop-scrub-label">${t(tr, 'js_crop_frame', 'Кадр')}</span>
            <input type="range" class="clip__crop-scrub" data-clip-id="${esc(domKey)}" min="0" max="100" step="0.1" value="0">
            <span class="clip__crop-time" data-clip-id="${esc(domKey)}">00:00</span>
            <span class="clip__crop-coords dev-only" data-clip-id="${esc(domKey)}">X: ${(crop.x * 100).toFixed(0)}% Y: ${(crop.y * 100).toFixed(0)}% W: ${(crop.width * 100).toFixed(0)}% H: ${(crop.height * 100).toFixed(0)}%</span>
          </div>
        </div>

        <div class="clip__framing-actions">
          <button type="button" class="clip__ghost btn--rerender-framing" data-clip-id="${esc(domKey)}">
            ${t(tr, 'js_framing_rerender_btn', 'Перерендерить клип')}
          </button>
          <div class="clip__framing-status" aria-live="polite"></div>
        </div>


      </div>
    </div>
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
        b.setAttribute('aria-pressed', String(b.dataset.mode === newMode));
      });
      const editor = body.querySelector('.clip__crop-editor');
      if (editor) editor.classList.toggle('hidden', newMode !== 'manual');
    }
    const badge = card && card.querySelector('[data-framing-badge]');
    if (badge) badge.textContent = newMode;
    syncTabSummary(card, 'frame');
    return;
  }

  const lockBtn = target.closest && target.closest('.clip__crop-lock');
  if (lockBtn) {
    const domKey = lockBtn.dataset.clipId;
    const fState = framingState(domKey);
    fState.aspect_locked = fState.aspect_locked === false ? true : false;
    lockBtn.classList.toggle('is-active', fState.aspect_locked);
    lockBtn.setAttribute('aria-pressed', String(fState.aspect_locked));
    const tr = currentTr();
    lockBtn.textContent = fState.aspect_locked
      ? t(tr, 'js_crop_lock_on', 'Пропорция 9:16')
      : t(tr, 'js_crop_lock_off', 'Свободная рамка');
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
    const res = await submitRender('framing', '/api/clips/rerender-framing', payload);
    let data = await res.json();
    if (!res.ok) {
      const err = new Error(workErrorMessage(data.detail, `HTTP ${res.status}`));
      err.status = res.status;
      err.errorType = ['render_queue_full', 'render_already_queued', 'render_queue_unavailable'].includes(data.detail) ? 'busy'
        : res.status === 400 ? 'refusal' : 'error';
      throw err;
    }
    if (res.status === 202 && data.render_id) {
      if (statusEl) statusEl.textContent = t(tr, 'js_render_queued', 'Ожидает свободного GPU…');
      data = await waitForRenderAttempt(res, data.render_id, (state) => {
        if (state === 'running' && statusEl) {
          statusEl.textContent = t(tr, 'js_framing_processing', 'Рендер кадрирования в ffmpeg…');
        } else if (state === 'unavailable' && statusEl) {
          statusEl.textContent = renderQueueUnavailableMessage();
        }
      });
    }

    [card].concat(twinCards(card)).forEach(target => {
      applyFramingResult(target, data, input.value.trim(), tr);
    });

    if (statusEl) {
      statusEl.textContent = `✓ ${t(tr, 'js_framing_ready_version', 'Готово: версия')} ${data.version_id} (${data.template || data.mode})`;
      statusEl.className = 'clip__framing-status is-success';
    }
  } catch (err) {
    handleRenderSessionExpiry(err, { askToSignIn, refreshAccount });
    if (statusEl) {
      const isRefusal = err.errorType === 'refusal' || err.errorType === 'capacity'
        || err.errorType === 'storage' || err.errorType === 'busy'
        || err.status === 400 || err.status === 402;
      if (isRefusal) {
        statusEl.textContent = err.status === 402 ? t(tr, 'quota_storage_empty',
          'Лимит хранения готовых клипов исчерпан. Удалите старые нарезки или дождитесь их очистки.')
          : err.errorType === 'capacity' ? diskSpaceMessage()
            : workErrorMessage(err.message, err.message || String(err));
        statusEl.className = 'clip__framing-status is-refusal';
      } else {
        statusEl.textContent = `${t(tr, 'js_framing_error_prefix', 'Ошибка:')} ${err.message || String(err)}`;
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

/* Что применено в версии — подписи с цветной меткой под номером: музыка,
   вставка, кадр, заголовок (цвета вкладок внизу окна). Сервер помнит, что
   сделал каждый шаг (jobs/clip_versions.public): прожиг — музыку, вставку и
   заголовок (если его не убрали крестиком), перекадрирование — кадр. */
const VERSION_LAYERS = [
  ['music', 'js_ver_music', 'музыка', v => Boolean(v.music)],
  ['footage', 'js_ver_footage', 'вставка', v => Boolean(v.footage)],
  ['frame', 'js_ver_frame', 'кадр', v => v.kind === 'framing'],
  ['title', 'js_ver_title', 'заголовок', v => v.kind === 'burn' && !v.title_off],
];

/* Значки слоёв — те же рисунки, что на вкладках внизу окна: столбики
   музыки, кадр с роликом под ним, пунктирная рамка кадрирования, «Aa». */
const VERSION_ICONS = {
  music: `<svg viewBox="0 0 10 10"><path d="M1 9V6" stroke-width="1.6"
    style="stroke:var(--azure)"/><path d="M3.7 9V3" stroke-width="1.6" style="stroke:var(--acid)"/>
    <path d="M6.3 9V1" stroke-width="1.6" style="stroke:var(--flare)"/><path d="M9 9V5" stroke-width="1.6"
    style="stroke:var(--punch)"/></svg>`,
  footage: `<svg viewBox="0 0 10 11"><rect x="1.5" y="1" width="7" height="4" fill="none"
    stroke-width="1.2" style="stroke:var(--paper-500, #c9c6bf)"/><rect x="1.5" y="6.5" width="7"
    height="3.5" style="fill:var(--acid)"/></svg>`,
  frame: `<svg viewBox="0 0 9 12"><rect x="1" y="1" width="7" height="10" fill="none" stroke-width="1.2"
    stroke-dasharray="2 1.4" style="stroke:var(--punch)"/></svg>`,
  title: '<b>Aa</b>',
  off: '<b class="is-struck">Aa</b>',
};

/* Что в версии словами — для подсказки и экранного диктора. */
function versionDetails(v, tr) {
  if (v.kind === 'original') return t(tr, 'js_ver_none', 'без правок');
  const parts = [];
  if (v.music) parts.push(t(tr, 'js_ver_music', 'музыка'));
  if (v.footage) parts.push(t(tr, 'js_ver_footage', 'вставка'));
  if (v.kind === 'framing') {
    const labels = framingModeLabels(tr);
    parts.push(`${t(tr, 'js_ver_frame', 'кадр')}: ${labels[v.mode] || v.mode || labels.auto}`);
  }
  if (v.kind === 'burn') {
    parts.push(v.title_off ? t(tr, 'js_ver_title_off', 'без заголовка')
                           : t(tr, 'js_ver_title', 'заголовок'));
  }
  return parts.join(', ');
}

/* Время версии: сегодняшняя — часы и минуты, давняя — число и месяц. */
function versionTime(v) {
  const when = v.created_at ? new Date(v.created_at) : null;
  if (!when || isNaN(when)) return { short: '', full: '' };
  const today = new Date().toDateString() === when.toDateString();
  const pad = n => String(n).padStart(2, '0');
  return {
    short: today ? `${pad(when.getHours())}:${pad(when.getMinutes())}`
                 : `${pad(when.getDate())}.${pad(when.getMonth() + 1)}`,
    full: when.toLocaleString(undefined, { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }),
  };
}

/* Версия — номер и время: по ним человек и ориентируется, состав — значки
   под ними и подсказка. Служебное «v2» наружу не выходит: исходник подписан
   словом, а правки считаются от него с единицы — v2 на сервере это «01». */
function versionPills(domKey, tr) {
  const state = clipVersions.get(domKey);
  const list = (state && state.versions) || [];
  return list.map(v => {
    const id = v.version_id || v.id;
    const active = id === state.active;
    const original = v.kind === 'original';
    const n = Math.max(1, (Number(v.n) || Number(String(id || '').replace(/^v/, '')) || 2) - 1);
    const number = original ? t(tr, 'js_ver_original', 'Исходник') : String(n).padStart(2, '0');
    const name = original ? t(tr, 'js_ver_original', 'Исходник')
                          : `${t(tr, 'js_ver_n', 'Версия')} ${n}`;
    const time = versionTime(v);
    const hint = [name, time.full].filter(Boolean).join(' · ') + ' — ' + versionDetails(v, tr);
    const applied = VERSION_LAYERS.filter(([, , , on]) => on(v))
      .map(([key, labelKey, label]) =>
        `<span class="clip__ver-tag is-${key}"><i>${VERSION_ICONS[key]}</i>${esc(t(tr, labelKey, label))}</span>`);
    if (v.kind === 'burn' && v.title_off) {
      applied.push(`<span class="clip__ver-tag is-off"><i>${VERSION_ICONS.off}</i>${esc(t(tr, 'js_ver_title_off', 'без заголовка'))}</span>`);
    }
    const what = applied.length ? applied.join('')
      : `<span class="clip__ver-tag is-none">${esc(original ? t(tr, 'js_ver_none', 'без правок')
                                                            : t(tr, 'js_ver_burn', 'прожиг'))}</span>`;
    return `<button type="button" class="clip__ver${active ? ' is-active' : ''}${original ? ' is-original' : ''}"
        data-version-id="${esc(id)}" aria-pressed="${active}" title="${esc(hint)}" aria-label="${esc(hint)}">
        <span class="clip__ver-top" aria-hidden="true">
          <span class="clip__ver-n">${esc(number)}</span>
          <span class="clip__ver-t">${esc(time.short)}</span>
        </span>
        <span class="clip__ver-what" aria-hidden="true">${what}</span>
      </button>`;
  }).join('');
}

/* Полоса «Версии» под плеером. Видна, когда есть из чего выбирать: исходник
   и хотя бы одна правка. Исходник первый — вернуться к нему можно всегда. */
function versionStrip(domKey, c, tr) {
  if (c && Array.isArray(c.versions) && !clipVersions.has(domKey)) {
    clipVersions.set(domKey, { versions: c.versions, active: c.active_version || null });
  }
  const state = clipVersions.get(domKey);
  const many = state && state.versions && state.versions.length > 1;
  return `<div class="clip__vers"${many ? '' : ' hidden'}>
      <span class="clip__vers-label" id="clipvers-${esc(domKey)}">${t(tr, 'js_versions', 'Версии')}</span>
      <div class="clip__vers-list" role="group" aria-labelledby="clipvers-${esc(domKey)}">${many ? versionPills(domKey, tr) : ''}</div>
      <span class="clip__vers-status" aria-live="polite"></span>
    </div>`;
}

function syncVersionStrip(card, tr = currentTr()) {
  const input = card && card.querySelector('.clip__title-input');
  const strip = card && card.querySelector('.clip__vers');
  if (!input || !strip) return;
  const state = clipVersions.get(input.dataset.clipId);
  const many = Boolean(state && state.versions && state.versions.length > 1);
  strip.hidden = !many;
  const list = strip.querySelector('.clip__vers-list');
  if (list) list.innerHTML = many ? versionPills(input.dataset.clipId, tr) : '';
}

function setClipVersions(card, versions, active) {
  if (!Array.isArray(versions)) return;
  const input = card && card.querySelector('.clip__title-input');
  if (!input) return;
  const current = active || (versions.find(v => v.active) || {}).version_id || null;
  clipVersions.set(input.dataset.clipId, { versions, active: current });
  syncVersionStrip(card);
}

function handleVersionClick(e) {
  const pill = e.target.closest('.clip__ver');
  if (!pill || pill.disabled || pill.classList.contains('is-active')) return;
  const card = pill.closest('.clip');
  if (card) switchCardVersion(card, pill.dataset.versionId, currentTr());
}

// A version change can commit even when its HTTP response is lost. Read the
// authoritative clip before reporting a transport error to the editor.
async function reconcileClipVersion(card, expectedVersion, jobId, epoch, tr) {
  if (!jobId || !card.dataset.serverKey) return { checked: false };
  let response;
  try {
    response = await fetchWithTimeout('/api/jobs/' + encodeURIComponent(jobId),
      { cache: 'no-store' }, 8_000, async res => ({
        status: res.status, ok: res.ok, body: res.ok ? await res.json() : null,
      }));
  } catch {
    return { checked: false };
  }
  if (disposed || epoch !== accountEpoch || CURRENT_JOB !== jobId || !card.isConnected) {
    return { stale: true };
  }
  if (response.status === 401) {
    handleRenderSessionExpiry({ status: 401 }, { askToSignIn, refreshAccount });
    return { authExpired: true };
  }
  if (!response.ok || !Array.isArray(response.body?.clips)) return { checked: false };
  const clip = response.body.clips.find(item => clipServerKey(item) === card.dataset.serverKey);
  if (!clip || !clip.active_version) return { checked: false };
  const active = clip.versions?.find(version =>
    (version.version_id || version.id) === clip.active_version);
  const data = { ...clip, restored: active?.kind === 'original' };
  [card].concat(twinCards(card)).forEach(target =>
    applyFramingResult(target, data, clip.title || '', tr));
  return { checked: true, matched: clip.active_version === expectedVersion };
}

async function switchCardVersion(card, verId, tr) {
  const input = card.querySelector('.clip__title-input');
  if (!input) return;
  const statusEl = card.querySelector('.clip__vers-status');
  const jobId = CURRENT_JOB;
  const epoch = accountEpoch;

  let clipUrl = input.dataset.url;
  if (!isValidClipUrl(clipUrl)) {
    clipUrl = recoverClipUrl(card);
  }
  if (!isValidClipUrl(clipUrl)) {
    if (statusEl) {
      statusEl.textContent = t(tr, 'js_clip_url_damaged', 'Ссылка на исходный клип утеряна. Пожалуйста, обновите список клипов (перезагрузите страницу).');
      statusEl.className = 'clip__vers-status is-error';
    }
    return;
  }

  const pills = [...card.querySelectorAll('.clip__ver')];
  pills.forEach(pill => { pill.disabled = true; });
  if (statusEl) {
    // Ожидание — кольцом, как у плиток в нарезке. Слова остаются только для
    // экранного диктора: на экране они лишь дёргали строку.
    statusEl.innerHTML = `<span class="vh">${esc(t(tr, 'js_ver_switching', 'Переключаю…'))}</span>`;
    statusEl.className = 'clip__vers-status is-busy';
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
    if (!res.ok) throw Object.assign(
      new Error(data.detail ? String(data.detail) : `HTTP ${res.status}`),
      { status: res.status });

    [card].concat(twinCards(card)).forEach(target => {
      applyFramingResult(target, data, input.value.trim(), tr);
    });

    if (statusEl) {
      statusEl.textContent = `✓ ${t(tr, 'js_framing_active_version', 'Активна версия')} ${verId}`;
      statusEl.className = 'clip__vers-status is-success';
    }
  } catch (err) {
    if (disposed || epoch !== accountEpoch || CURRENT_JOB !== jobId || !card.isConnected) return;
    if (err.status == null || err.status >= 500) {
      const recovered = await reconcileClipVersion(card, verId, jobId, epoch, tr);
      if (recovered.stale) return;
      if (recovered.authExpired) {
        if (statusEl) {
          statusEl.textContent = '';
          statusEl.className = 'clip__vers-status';
        }
        return;
      }
      if (recovered.matched) {
        if (statusEl) {
          statusEl.textContent = `✓ ${t(tr, 'js_framing_active_version', 'Активна версия')} ${verId}`;
          statusEl.className = 'clip__vers-status is-success';
        }
        return;
      }
      if (!recovered.checked) {
        if (statusEl) {
          statusEl.textContent = t(tr, 'js_clip_result_unknown',
            'Не удалось проверить результат. Обновите страницу.');
          statusEl.className = 'clip__vers-status is-error';
        }
        return;
      }
    }
    handleRenderSessionExpiry(err, { askToSignIn, refreshAccount });
    if (statusEl) {
      statusEl.textContent = `${t(tr, 'js_ver_switch_err', 'Не удалось переключить')}: `
        + (err.status === 402 ? t(tr, 'quota_storage_empty',
          'Лимит хранения готовых клипов исчерпан. Удалите старые нарезки или дождитесь их очистки.')
          : err.status === 429 ? t(tr, 'js_ops_err_rate',
            'Слишком часто — попробуйте через несколько минут.')
            : workErrorMessage(err.message, err.message || String(err)));
      statusEl.className = 'clip__vers-status is-error';
    }
  } finally {
    card.querySelectorAll('.clip__ver').forEach(pill => { pill.disabled = false; });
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

  const activeVer = fState.active_version;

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
  const styleId = domKey.dataset.style || 'tiktok_classic';
  const base = baseSizeFor(titleStyleMeta, styleId);
  const width = frameWidthOf(card);
  const vars = previewVars(values, base, width, 1080, emScaleOf(titleStyleMeta, styleId));
  for (const [name, value] of Object.entries(vars)) overlay.style.setProperty(name, value);
  overlay.dataset.position = values.position;
  const box = card.querySelector('.clip__preview-box');
  if (box && width) box.dataset.frameWidth = String(Math.round(width));
  watchFrameWidth(card);
  // Открывать заголовок имеет смысл только когда его правят: наблюдатель за
  // размером не должен возвращать его на экран посреди воспроизведения.
  if (reveal) overlay.classList.remove('is-hidden');
  // Убранный заголовок — отдельный класс: таймер воспроизведения снимает и
  // ставит is-hidden и вернул бы надпись на экран.
  overlay.classList.toggle('is-off', titleOff.has(key));
}

function syncKnobLabels(card, values, tr) {
  const out = (name, text) => {
    const el = card.querySelector(`[data-out="${name}"]`);
    if (el) el.textContent = text;
  };
  out('size', `×${Number(values.size).toFixed(2)}`);
  out('outline', String(values.outline));
  out('shadow', String(values.shadow));
  // Оформление общее на прогон, а клипы разной длины: на коротком клипе
  // показываем, сколько заголовок провисит именно здесь.
  const durationKnob = card.querySelector('[data-knob="duration"]');
  const shown = durationKnob
    ? Math.min(Number(values.duration), Number(durationKnob.max))
    : Number(values.duration);
  out('duration', `${shown.toFixed(1)} ${t(tr, 'js_sec', 'с')}`);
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
  syncTabSummary(card, 'title');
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
  syncDownloadCta(card);

  const name = control.dataset.knob;
  if (control.type === 'checkbox') values[name] = control.checked;
  else if (control.type === 'range') values[name] = Number(control.value);
  else values[name] = control.value;

  const tr = currentTr();
  syncKnobLabels(card, values, tr);
  applyTitlePreview(card, true);
  syncAllStyles(card, values, tr);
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

/* Оформление заголовка одно на весь прогон: правка на одной карточке сразу
   переносится на все остальные. Подбирать одни и те же кегль, цвет и подложку
   на каждом клипе заново — ровно та работа, которую человек делать не хочет.

   Значения копируются в собственный объект каждой карточки, а не связываются
   общим: у карточек бывают разные профили субтитров, и «Вернуть как в
   профиле» должно возвращать каждую к её собственному. Пары одного момента
   по-прежнему делят объект (его связал renderClips) — им копия не мешает. */
function syncAllStyles(card, values, tr) {
  const twins = new Set(twinCards(card));
  document.querySelectorAll('.clip').forEach(other => {
    if (other === card) return;
    const field = other.querySelector('.clip__title-input');
    const key = field && field.dataset.clipId;
    if (!key) return;
    if (twins.has(other)) {
      // Обычно объект пары уже общий. Если по какой-то причине нет — сводим
      // здесь, иначе контролы показывали бы одно, а в прожиг ушло бы другое.
      titleStyles.set(key, values);
    } else {
      const own = titleStyles.get(key);
      if (!own) return;
      if (own !== values) Object.assign(own, values);
    }
    // Пометку «правлено» ставим только паре. Прочие карточки можно спокойно
    // пересобирать на пополнении списка: значения живут в titleStyles, и
    // новая разметка возьмёт их оттуда же.
    if (twins.has(other)) other.dataset.touched = '1';
    const current = titleStyles.get(key);
    syncKnobControls(other, current);
    syncKnobLabels(other, current, tr);
    applyTitlePreview(other, twins.has(other));
    syncDownloadCta(other);
  });
}

/* Пресет применяется так же, как ручная правка: к этой карточке и ко всем
   остальным, и запоминается для следующих прогонов. */
function applyPresetValues(card, values) {
  const input = card.querySelector('.clip__title-input');
  const own = input && titleStyles.get(input.dataset.clipId);
  if (!own) return;
  Object.assign(own, values);
  const tr = currentTr();
  card.dataset.touched = '1';
  syncDownloadCta(card);
  syncKnobControls(card, own);
  syncKnobLabels(card, own, tr);
  applyTitlePreview(card, true);
  syncAllStyles(card, own, tr);
  rememberStyle(own);
}

function handleTitlePresetClick(e) {
  const apply = e.target.closest('.clip__preset-apply');
  const del = e.target.closest('.clip__preset-del');
  const save = e.target.closest('.clip__preset-save-btn');
  if (!apply && !del && !save) return;
  const card = (apply || del || save).closest('.clip');
  if (!card) return;

  if (apply) {
    const preset = listPresets().find(p => p.id === apply.dataset.preset);
    if (preset) applyPresetValues(card, preset.values);
    return;
  }
  if (del) {
    deletePreset(del.dataset.preset);
    refreshPresetLists();
    return;
  }
  const nameField = card.querySelector('.clip__preset-name');
  const input = card.querySelector('.clip__title-input');
  const values = input && titleStyles.get(input.dataset.clipId);
  const name = nameField ? nameField.value.trim() : '';
  if (!values) return;
  if (!name) {
    if (nameField) nameField.focus();
    return;
  }
  savePreset(name, values);
  nameField.value = '';
  refreshPresetLists();
}

/* Enter в поле названия сохраняет пресет, а не отправляет форму вокруг. */
function handleTitlePresetKey(e) {
  if (e.key !== 'Enter' || !e.target.closest('.clip__preset-name')) return;
  e.preventDefault();
  const btn = e.target.closest('.clip__preset-save')?.querySelector('.clip__preset-save-btn');
  if (btn) btn.click();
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
  player.style.filter = previewFilter(values, player.dataset.footBase ? null : bakedGradeOf(player));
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
  syncTabSummary(card, 'color');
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
    syncDownloadCta(twin);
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
  syncDownloadCta(card);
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
  syncDownloadCta(card);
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
  syncDownloadCta(card);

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
  syncAllStyles(card, values, tr);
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
  syncDownloadCta(card);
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
    syncDownloadCta(twin);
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
    burnSingleCard(card, currentTr());
    return;
  }

  applyTitlePreview(card, true);
  const status = card.querySelector('.clip__title-status');
  if (status && !status.classList.contains('is-warn')) {
    status.textContent = t(currentTr(), 'js_title_applied',
                           'Название обновлено в превью. «Вшить и скачать» запишет его в файл, Ctrl+Enter — только вшить.');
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
  if (err && err.errorType === 'busy') return workErrorMessage(err.message, err.message);
  if (status === 402) return t(tr, 'quota_storage_empty',
    'Лимит хранения готовых клипов исчерпан. Удалите старые нарезки или дождитесь их очистки.');
  if (status === 429) return t(tr, 'js_ops_err_rate',
    'Слишком часто — попробуйте через несколько минут.');
  if (status === 503 && (err.message === 'pilot_paused' || err.message === 'disk_space_low')) {
    return workErrorMessage(err.message, err.message);
  }
  if (status === 503 && (err.errorType === 'capacity' || err.message === diskSpaceMessage())) {
    return diskSpaceMessage();
  }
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
  if (card.dataset) card.dataset.settling = '1';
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

  const restoreBtn = card.querySelector('.clip__restore');
  if (restoreBtn) {
    const activeVersion = data.active_version || data.version_id;
    const originalExists = Array.isArray(data.versions)
      && data.versions.some(version => (version.version_id || version.id) === 'v1');
    const restorable = typeof data.restorable === 'boolean'
      ? data.restorable : originalExists && activeVersion !== 'v1';
    restoreBtn.classList.toggle('hidden', !restorable);
    disarmRestore(card);
  }

  // Прожиг, перекадрирование и переключение отвечают свежей историей версий.
  if (data.versions) setClipVersions(card, data.versions, data.active_version || data.version_id);

  const files = data.files || {};
  const freshDownload = (kind, fallback) => files[kind]
    ? `/api/clips/${encodeURIComponent(files[kind])}/download` : fallback;
  const player = card.querySelector('.clip__player');
  if (player) {
    const curTime = player.currentTime || 0;
    const isPaused = player.paused;
    // Новая версия — новые строки файлов в сервисе. Через 15 минут ссылка
    // протухнет, и обновлять её надо уже на новую версию, а не на прежнюю.
    if (files.vertical || files.horizontal) player.dataset.fileId = files.vertical || files.horizontal;
    const activeVideo = (isNonEmptyString(data.vertical_url) && data.vertical_url) ||
                        (isNonEmptyString(data.url) && data.url) ||
                        (field && (field.dataset.vurl || field.dataset.url));
    if (activeVideo) {
      // Новый файл — плеер на нём, а не на чистом мастере прежней версии.
      delete player.dataset.liveBase;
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
  settleFootage(card, data);
  if (data.restored) clearClipPicks(card);
  if (card.dataset.words && data.versions && field) {
    // Версия, в которую вшиты субтитры (или явно без них), задаёт ручки
    // вкладки; исходник после нарезки (null) оставляет выбор как есть.
    const burned = burnedSubtitles(data.versions);
    const prev = subtitleStates.get(field.dataset.clipId) || normalizeSubState({});
    if (burned === 'off') storeSubtitleState(card, { ...prev, enabled: false });
    else if (burned) storeSubtitleState(card, normalizeSubState({ enabled: true, ...burned }));
  }
  // Файл сменился — теперь в нём то, что сказала версия. Отметка снимает
  // и пересчитывает плеер с наложениями (syncDownloadCta).
  if (card.dataset) delete card.dataset.settling;
  markBaked(card);

  const ctaBtn = card.querySelector('.clip__cta a');
  if (ctaBtn) {
    const activeCta = (isNonEmptyString(data.vertical_url) && data.vertical_url) ||
                      (isNonEmptyString(data.url) && data.url) ||
                      (field && (field.dataset.vurl || field.dataset.url));
    if (activeCta) {
      ctaBtn.href = freshDownload(isNonEmptyString(data.vertical_url) ? 'vertical' : 'horizontal', activeCta);
      ctaBtn.download = downloadName(newTitle || (field ? field.value.trim() : ''), activeCta);
    }
  }
  card.querySelectorAll('.clip__files a').forEach(a => {
    if (a.textContent.includes('9:16') && isNonEmptyString(data.vertical_url)) {
      a.href = freshDownload('vertical', data.vertical_url);
    } else if (a.textContent.includes('16:9') && isNonEmptyString(data.url)) {
      a.href = freshDownload('horizontal', data.url);
    }
  });

  // Во второй карточке прожиг никто не запускал, и её статус обязан сказать,
  // почему её файл вдруг изменился.
  const status = card.querySelector('.clip__title-status');
  if (status && !(card.dataset && card.dataset.burning)
      && !card.querySelector('.clip__ver:disabled')) {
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
  const jobId = CURRENT_JOB;
  const epoch = accountEpoch;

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
    if (disposed || epoch !== accountEpoch || CURRENT_JOB !== jobId || !card.isConnected) return;
    if (err.status == null || err.status >= 500) {
      const recovered = await reconcileClipVersion(card, 'v1', jobId, epoch, tr);
      if (recovered.stale) return;
      if (recovered.authExpired) {
        if (statusEl) {
          statusEl.textContent = '';
          statusEl.className = 'clip__title-status';
        }
        return;
      }
      if (recovered.matched) {
        if (statusEl) {
          statusEl.textContent = t(tr, 'js_restored_ok', '✓ Возвращено исходное видео');
          statusEl.className = 'clip__title-status is-success';
        }
        return;
      }
      if (!recovered.checked) {
        if (statusEl) {
          statusEl.textContent = t(tr, 'js_clip_result_unknown',
            'Не удалось проверить результат. Обновите страницу.');
          statusEl.className = 'clip__title-status is-error';
        }
        return;
      }
    }
    handleRenderSessionExpiry(err, { askToSignIn, refreshAccount });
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

async function burnSingleCard(card, tr) {
  const input = card.querySelector('.clip__title-input');
  if (!input) return { ok: false, error: new Error('no_input') };
  const statusEl = card.querySelector('.clip__title-status');
  const newTitle = input.value.trim();
  if (card.dataset.burning) return { ok: false, error: new Error('busy') };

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
    title_style: titleStyleForBurn(input.dataset.clipId),
    color_grade: pickColorGrade(colorGrades.get(input.dataset.clipId)),
    // Трек из вкладки «Музыка» — если выбран и сервер разрешает вшивание.
    music: await musicForBurn(card),
    // Ролик из вкладки «Вставка» — если выбран и у клипа есть вертикаль.
    footage: footageForBurn(card),
    // Субтитры из вкладки «Субтитры» (у клипов со словами) и профиль
    // заголовка — отдельно от них: заголовок от субтитров не зависит.
    subtitles: subtitlesForBurn(card),
    title_profile: input.dataset.style || null,
  };

  card.dataset.touched = '1';
  setDownloadBusy(card, true, tr);
  input.disabled = true;
  const stopTicker = burnTicker(statusEl, t(tr, 'js_burning', 'Вшиваю…'));
  if (statusEl) statusEl.className = 'clip__title-status';

  try {
    const res = await submitRender('title', '/api/clips/rerender-title', payload);
    let data = await res.json();
    if (!res.ok) {
      const failure = new Error(workErrorMessage(data.detail, `HTTP ${res.status}`));
      failure.status = res.status;
      failure.errorType = ['render_queue_full', 'render_already_queued', 'render_queue_unavailable'].includes(data.detail)
        ? 'busy' : 'error';
      throw failure;
    }
    // Сервис прожигает в очереди и сразу отвечает 202 с номером задачи;
    // локальный инструмент — на месте и отвечает итогом.
    if (res.status === 202 && data.render_id) {
      stopTicker();
      if (statusEl) statusEl.textContent = t(tr, 'js_render_queued', 'Ожидает свободного GPU…');
      data = await waitForRenderAttempt(res, data.render_id, (state) => {
        if (state === 'running' && statusEl) {
          statusEl.textContent = t(tr, 'js_burning', 'Вшиваю…');
        } else if (state === 'unavailable' && statusEl) {
          statusEl.textContent = renderQueueUnavailableMessage();
        }
      });
    }

    [card].concat(twinCards(card)).forEach(target => applyBurnResult(target, data, newTitle, tr));
    stopTicker();
    if (statusEl) {
      statusEl.textContent = data.music && data.footage
        ? t(tr, 'js_foot_burned_music', '✓ Вшито в видео с треком и вставкой')
        : data.footage ? t(tr, 'js_foot_burned', '✓ Вшито в видео вместе со вставкой')
        : data.music ? t(tr, 'js_music_burned', '✓ Вшито в видео вместе с треком')
        : t(tr, 'js_burned_ok', '✓ Вшито в видео');
      statusEl.className = 'clip__title-status is-success';
    }
    return { ok: true, data };
  } catch (err) {
    handleRenderSessionExpiry(err, { askToSignIn, refreshAccount });
    stopTicker();
    if (statusEl) {
      statusEl.textContent = `${t(tr, 'js_burn_err', 'Ошибка вшивания')}: ${burnErrorText(err, tr)}`;
      statusEl.className = 'clip__title-status is-error';
      statusEl.title = err.message || String(err);
    }
    return { ok: false, error: err };
  } finally {
    stopTicker();
    input.disabled = false;
    setDownloadBusy(card, false, tr);
  }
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
      cancel.className = 'btn--burn-all-cancel';
      cancel.textContent = t(tr, 'js_burn_cancel', 'Отмена');
      btn.after(cancel);
    }
    return;
  }

  // Второй клик запускает пакетный прожиг
  disarmBurnAll(allBtns, false);
  await burnAllCards(tr, null);
}

/* Вшить оформление во все клипы прогона, где в файле не то, что в окне.
   Уже вшитые не трогаются: прожиг стоит минут, а новая версия с тем же
   содержимым никому не нужна. Ход виден на кнопке над колодой и, если
   запуск из меню клипа, — в строке статуса этого клипа. */
async function burnAllCards(tr, fromCard) {
  if (isBatchBurning) return;
  const allBtns = Array.from(document.querySelectorAll('.btn--burn-all'));
  const cards = unbakedCards();
  const note = fromCard && fromCard.querySelector('.clip__title-status');
  const say = (text, cls = '') => {
    if (!note) return;
    note.textContent = text;
    note.className = 'clip__title-status' + (cls ? ' ' + cls : '');
  };
  const progress = (done) => t(tr, 'js_burn_all_progress', 'Вшиваю ({done}/{total})…')
    .replace('{done}', String(done)).replace('{total}', String(cards.length));

  if (!cards.length) {
    allBtns.forEach(b => {
      b.textContent = t(tr, 'js_burn_all_none', 'Во всех клипах всё вшито');
      setTimeout(() => {
        b.textContent = b.dataset.idleText || t(tr, 'js_burn_all_btn', 'Вшить во все клипы');
      }, 3000);
    });
    say(t(tr, 'js_burn_all_none', 'Во всех клипах всё вшито'));
    return;
  }

  isBatchBurning = true;
  allBtns.forEach(b => {
    if (!b.dataset.idleText) b.dataset.idleText = b.textContent.trim();
    b.disabled = true;
    b.classList.add('is-burning');
    b.textContent = progress(0);
  });
  document.querySelectorAll('#clipsList .clip__dl-more').forEach(m => { m.disabled = true; });

  let doneCount = 0;
  let failedCount = 0;
  for (let i = 0; i < cards.length; i++) {
    allBtns.forEach(b => { b.textContent = progress(i + 1); });
    if (cards[i] !== fromCard) say(progress(i + 1));
    const res = await burnSingleCard(cards[i], tr);
    if (res.ok) doneCount++;
    else failedCount++;
  }

  isBatchBurning = false;
  document.querySelectorAll('#clipsList .clip__dl-more').forEach(m => { m.disabled = false; });
  const summary = failedCount === 0
    ? t(tr, 'js_burn_all_done', '✓ Вшито во все клипы') + ` (${doneCount})`
    : t(tr, 'js_burn_all_partial', 'Вшито {done} из {total}')
        .replace('{done}', String(doneCount)).replace('{total}', String(cards.length)) +
      ` (${failedCount} ${t(tr, 'js_burn_all_failed', 'с ошибкой')})`;
  say(summary, failedCount === 0 ? 'is-success' : 'is-error');
  allBtns.forEach(b => {
    b.disabled = false;
    b.classList.remove('is-burning');
    if (failedCount === 0) b.classList.add('is-success');
    b.textContent = summary;
    setTimeout(() => {
      b.classList.remove('is-success');
      b.textContent = b.dataset.idleText || t(tr, 'js_burn_all_btn', 'Вшить во все клипы');
    }, 4500);
  });
}

// initLegacy запускается при каждом заходе на главную, а document живёт
// дольше: без снятия старых обработчиков «детали» переключались бы дважды
// (то есть не открывались), а оценка уходила бы на сервер повторно.
if (clipClickHandlers) clipClickHandlers.forEach(h => document.removeEventListener('click', h));
clipClickHandlers = [handleRestoreTitle, handleCopyDescription,
                     handleBurnAllTitles, handleTitleStyleClick, handleTitlePresetClick,
                     handleColorGradeClick, handleMomentClick,
                     handleRevealTab, handleTileClick, handleStageClick,
                     handleFramingClick, handleClipTabClick, handleMusicClick,
                     handleFootageClick, handleCompositeClick, handleClipManageClick,
                     handleTabClearClick, handleTitleReturnClick, handleVersionClick, handleSubtitleClick,
                     handleDownloadMenuClick, handleCtaSync];
clipClickHandlers.forEach(h => document.addEventListener('click', h));

// Главная кнопка окна клипа: если в файле не то, что видно в окне, — сначала
// вшить, потом отдать файл. Пока идёт прожиг, нажатие ничего не делает.
downloadGate = (btn) => {
  const card = btn.closest('.clip');
  if (!card) return false;
  if (card.dataset.burning) return true;
  if (!unbakedDecor(card)) return false;
  burnAndDownload(card, currentTr());
  return true;
};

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

if (lanePointerHandlers) {
  document.removeEventListener('pointerdown', lanePointerHandlers[0]);
  document.removeEventListener('pointermove', lanePointerHandlers[1]);
  document.removeEventListener('pointerup', lanePointerHandlers[2]);
  document.removeEventListener('pointercancel', lanePointerHandlers[2]);
}
lanePointerHandlers = [handleLanePointerDown, handleLanePointerMove, handleLanePointerUp];
document.addEventListener('pointerdown', lanePointerHandlers[0]);
document.addEventListener('pointermove', lanePointerHandlers[1]);
document.addEventListener('pointerup', lanePointerHandlers[2]);
document.addEventListener('pointercancel', lanePointerHandlers[2]);

// Лента нарисована на холсте под ширину дорожки: окно изменилось — перерисовать.
if (laneResizeHandler) window.removeEventListener('resize', laneResizeHandler);
laneResizeHandler = handleLaneResize;
window.addEventListener('resize', laneResizeHandler);

if (clipInputHandlers) clipInputHandlers.forEach(h => document.removeEventListener('input', h));
clipInputHandlers = [handleTitleInput, handleTitleStyleInput, handleColorGradeInput, handleFramingInput,
                     handleMusicInput, handleFootageInput, handleCompositeInput, handleCtaSync];
clipInputHandlers.forEach(h => document.addEventListener('input', h));

if (clipChangeHandlers) clipChangeHandlers.forEach(h => document.removeEventListener('change', h));
clipChangeHandlers = [saveClipRating, handleFootageChange];
clipChangeHandlers.forEach(h => document.addEventListener('change', h));

if (clipKeydownHandlers) clipKeydownHandlers.forEach(h => document.removeEventListener('keydown', h));
clipKeydownHandlers = [handleDownloadMenuKey, handleTitleKeydown, handleStageKeydown, handleTitlePresetKey,
                       handleClipTabKey, handleLaneKey];
clipKeydownHandlers.forEach(h => document.addEventListener('keydown', h));

if (clipTimeupdateHandler) document.removeEventListener('timeupdate', clipTimeupdateHandler, true);
clipTimeupdateHandler = handlePlayerTimeUpdate;
document.addEventListener('timeupdate', clipTimeupdateHandler, true);

if (clipPauseHandler) document.removeEventListener('pause', clipPauseHandler, true);
clipPauseHandler = handlePlayerPause;
document.addEventListener('pause', clipPauseHandler, true);

// События плеера не всплывают, поэтому слушаются на захвате, как и два выше.
if (footageMediaHandler) {
  FOOTAGE_MEDIA_EVENTS.forEach(name => document.removeEventListener(name, footageMediaHandler, true));
}
footageMediaHandler = handleFootageMedia;
FOOTAGE_MEDIA_EVENTS.forEach(name => document.addEventListener(name, footageMediaHandler, true));

// Отрывок ролика при наведении на обложку во вкладке «Вставка».
const FOOTAGE_HOVER_EVENTS = ['pointerover', 'pointerout', 'focusin', 'focusout'];
if (footageHoverHandler) {
  FOOTAGE_HOVER_EVENTS.forEach(name => document.removeEventListener(name, footageHoverHandler));
}
footageHoverHandler = handleFootageHover;
FOOTAGE_HOVER_EVENTS.forEach(name => document.addEventListener(name, footageHoverHandler));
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
  $('startBtn').disabled = pilotHealthNeedsWatch();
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
    const response = await fetch('/api/jobs/' + encodeURIComponent(CURRENT_JOB) + '/cancel',
      { method: 'POST' });
    const answer = response.ok ? await response.json() : null;
    if (!response.ok || !answer?.ok) throw new Error('Cancellation not recorded');
  } catch (e) {
    console.error('Cancel request failed', e);
    if (btn) {
      btn.disabled = false;
      btn.textContent = tk('btn_cancel', 'Остановить');
    }
    showClipToast(tk('js_cancel_retry', 'Не удалось остановить. Проверьте статус и попробуйте ещё раз.'),
      { error: true });
  }
}

let hiddenPolls = 0;

/* Опрос прогона. Два запроса в полёте одновременно (такт интервала и
   возвращение вкладки из фона) прибавили бы одни и те же строки журнала
   дважды — поэтому следующий ждёт, пока вернётся предыдущий. В фоне
   спрашиваем раз в четыре такта: смотреть некому, а сервер общий. */
async function pollJob(jobId) {
  // Страницы прогона больше нет (ушли на другую страницу без перезагрузки) —
  // следить некуда.
  if (disposed || !$('status-section')) { stopRunWatch(); return false; }
  if (pollRequestInFlight) return true;
  if (document.hidden && (++hiddenPolls % 4)) return true;
  pollRequestInFlight = true;
  let data;
  try {
    const { status, ok, body } = await fetchWithTimeout(
      `/api/jobs/${jobId}?log_from=${LOG_AT}`, {}, 8_000,
      async (response) => ({ status: response.status, ok: response.ok,
                             body: response.ok ? await response.json() : null }));
    if (disposed || CURRENT_JOB !== jobId) return false;
    if (status === 404) {
      clearPollingOffline();
      // Сервер жив, но этой задачи не помнит: его перезапустили посреди работы.
      stopRunWatch();
      stopJobClock();
      forgetRun(jobId);
      announceRun(jobId, false);
      setRunNote(null);
      if ($('cancelBtn')) $('cancelBtn').style.display = 'none';
      failStatus(tk('err_title'), tk('err_restarted'));
      return false;
    }
    if (status === 401) {
      // Session expiry is not a server restart or a network outage. Stop
      // showing controls for this account, then let React adopt /auth/me.
      stopRunWatch();
      stopJobClock();
      announceRun(jobId, false);
      clearPollingOffline();
      CURRENT_JOB = null;
      CURRENT_RUN_ID = null;
      if ($('cancelBtn')) $('cancelBtn').style.display = 'none';
      hide('status-section');
      $('startBtn').disabled = pilotHealthNeedsWatch();
      void refreshAccount();
      return false;
    }
    if (!ok) throw new Error('HTTP ' + status);
    data = body;
    if (disposed || CURRENT_JOB !== jobId) return false;
    pollFails = 0;
    // A short polling outage does not mean the server-side run failed. Clear
    // the stale connection notice on the first successful status read and
    // let the ordinary response repaint progress below.
    clearPollingOffline();
  } catch {
    if (disposed || CURRENT_JOB !== jobId) return false;
    // Одиночный сбой сети не повод пугать: ждём трёх подряд.
    pollFails++;
    if (pollFails >= 3) {
      showPollingOffline();
    }
    return true;
  } finally {
    pollRequestInFlight = false;
  }
  applyJobState(jobId, data);
  return data.status === 'queued' || data.status === 'running' || data.status === 'publishing';
}

/* Keep polling through a temporary status outage. The run itself lives on the
   server, so stopping the interval here would strand a healthy job until the
   person reloads the page. Keep the last confirmed progress visible and mark
   it stale; the next successful read clears the notice. */
function showPollingOffline() {
  const section = $('status-section');
  if (!section || section.classList.contains('is-offline')) return;
  section.classList.add('is-offline');
  $('stageDetail').textContent = tk('err_offline', 'Сервер недоступен. Проверьте соединение.');
  $('stageDetail').classList.remove('hidden');
}

function clearPollingOffline() {
  const section = $('status-section');
  if (!section || !section.classList.contains('is-offline')) return;
  section.classList.remove('is-offline');
  $('stageDetail').classList.add('hidden');
}

/* Прогон закончился: опрос и часы встают, метка «следили» снимается — итог
   уже на экране, и при следующем заходе показывать его снова незачем. */
function finishRunWatch(jobId) {
  stopRunWatch();
  if (runWatchStop === stopRunWatch) runWatchStop = null;
  if (jobClock) stopJobClock();
  forgetRun(jobId);
  announceRun(jobId, false);
  window.dispatchEvent(new Event('peakclip:job-finished'));
  const note = $('runNote');
  if (note && note.dataset.kind !== 'finished') setRunNote(null);
}

/* Ответ сервера о прогоне — на экран. Отдельно от опроса: тем же путём
   показывается итог прогона, закончившегося, пока человека не было. */
function applyJobState(jobId, data) {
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
    'publishing': 'status_publishing',
    'done': 'step_done',
    'error': 'err_title',
    'cancelled': 'status_cancelled'
  };
  let translatedStage = data.status === 'queued'
    ? t(tr, 'status_queued', 'В очереди…')
    : data.status === 'publishing'
      ? t(tr, 'status_publishing', 'Публикую готовые клипы…')
      : (tr[stageMap[p.stage]] || p.label || '—');
  // Publication is an active final stage. Hold the bar below 100% until the
  // server confirms its terminal state, even if cutting already reported 100%.
  if (data.status === 'publishing') {
    p.stage = 'publishing';
    p.percent = Math.min(99, Math.max(98, Number(p.percent) || 0));
  }
  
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
  setBar(p);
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
    finishRunWatch(jobId);
    // Отмена списала прочитанную часть записи — остаток под кнопкой другой.
    refreshQuota();
    $('startBtn').disabled = pilotHealthNeedsWatch();
    if ($('cancelBtn')) $('cancelBtn').style.display = 'none';
    failStatus(tk('status_cancelled', 'Отменено'), tk('msg_cancelled', 'Задача отменена'));
    // Клипы, успевшие нарезаться до отмены, остаются — и ими можно управлять.
    settleRun(data);
    return;
  }

  // Клипы показываются по мере готовности, а не после всей нарезки: сервер
  // публикует каждый сразу, как он дописан на диск (см. on_clip в app.py).
  // Перерисовка всего списка дешева — их единицы.
  if (data.clips && data.clips.length
      && (data.status === 'running' || data.status === 'publishing')) {
    if (data.clips.length !== RENDERED_CLIPS) {
      RENDERED_CLIPS = data.clips.length;
      renderClips(data.clips, true);
    }
  }

  if (data.status === 'done' || data.status === 'error') {
    finishRunWatch(jobId);
    // Готово — минуты списаны; ошибка — вернулись. Остаток пересчитан сервером.
    refreshQuota();
    $('startBtn').disabled = pilotHealthNeedsWatch();
    if ($('cancelBtn')) $('cancelBtn').style.display = 'none';
    settleRun(data);

    if (data.status === 'error') {
      // Если часть клипов уже сохранилась, оставляем их доступными и после
      // обновления страницы. Ошибка хранилища не должна прятать рабочий файл.
      if (data.clips && data.clips.length) renderClips(data.clips);
      const explanation = data.error_code === 'queue_lost'
        ? tk('err_queue_lost') : (data.error || tk('err_unknown'));
      failStatus(tk('err_title'), tk('err_failed') + explanation);
      return;
    }
    renderPlot(data.plot_url);

    if (!data.clips.length) {
      show('clips-section');
      clearVerdict();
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
    $('startBtn').setAttribute('data-i18n', isYoutube ? 'btn_start_youtube' :
      this.value === 'kick' ? 'hero_btn_run_kick' : 'btn_start');
    $('optRawHint').setAttribute('data-i18n', isYoutube ? 'opt_raw_h_youtube' : 'opt_raw_h');
    $('stepScan').setAttribute('data-i18n', isYoutube ? 'step_scan_youtube' : 'step_scan');
    const creditHint = $('sourceCreditHint');
    if (creditHint) {
      creditHint.setAttribute('data-i18n', isYoutube ? 'tgl_credit_h_youtube' : this.value === 'kick' ? 'tgl_credit_h_kick' : 'tgl_credit_h');
    }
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
    } else if (this.value === 'kick') {
      modeContainer.style.display = 'none';
      lblUrl.setAttribute('data-i18n', 'lbl_url');
      inputUrl.placeholder = 'https://kick.com/channel/videos/00000000-0000-0000-0000-000000000000';
      hintUrl.setAttribute('data-i18n', 'hint_url_kick');
      if (urlCue) {
        urlCue.setAttribute('data-i18n', 'plc_url_kick');
        urlCue.textContent = 'https://kick.com/channel/videos/…';
      }
      seqPausePlayer();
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
    setPageSource(this.value, false);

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

  const creditHint = document.getElementById('sourceCreditHint');
  if (creditHint) {
    creditHint.setAttribute('data-i18n', src === 'youtube' ? 'tgl_credit_h_youtube' : src === 'kick' ? 'tgl_credit_h_kick' : 'tgl_credit_h');
  }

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
  if (ON_FORM) initQuotaForm();
  // Перезашли посреди прогона — тот же экран прогона, а не чистая форма
  // (план 2026-10-07). После initQuotaForm: остаток тарифа под кнопкой
  // нужен и здесь.
  if (ON_FORM) {
    const retryId = new URLSearchParams(window.location.search).get('retryRun');
    if (retryId) resumeWithRetry();
    else resumeRun();
  }

  /* Правка клипа из истории. Окно то же, что сразу после нарезки: вкладка
     истории ставит у себя ClipStage и зовёт initLegacy — без формы запуска
     (ON_FORM) остаются ровно окно и его обработчики. Сервер отдаёт
     законченный прогон тем же ответом, что и во время нарезки
     (GET /api/jobs/{id}): свежие подписанные ссылки, оформление, цветокор,
     версии кадра. Прогон ложится в стопку окна, и нужный клип открывается —
     человек остаётся на странице истории. */
  async function openRunForEditing(jobId, candidateId, intent = null) {
    const requestEpoch = accountEpoch;
    let accountAtStart;
    try {
      accountAtStart = await loadAccount();
    } catch {
      return;
    }
    if (disposed || requestEpoch !== accountEpoch) return;
    const ownerAtStart = accountAtStart?.email || null;
    // `initLegacy` can mount before useAccount's first /me request settles.
    // Pin the owner once that shared request resolves; subsequent account
    // events increment the epoch and invalidate this editor request.
    activeAccountEmail = ownerAtStart;
    const stillCurrent = () => !disposed && requestEpoch === accountEpoch
      && ownerAtStart === activeAccountEmail;
    let data;
    try {
      const res = await fetch('/api/jobs/' + encodeURIComponent(jobId));
      if (!stillCurrent()) return;
      if (res.status === 401) { askToSignIn(); return; }
      if (!res.ok) throw new Error('HTTP ' + res.status);
      data = await res.json();
    } catch {
      if (stillCurrent()) showBanner(tk('err_edit_open',
        'Не удалось открыть клип для правки. Вернитесь в историю и попробуйте ещё раз.'));
      return;
    }
    if (!stillCurrent()) return;
    const clips = data.clips || [];
    if (!clips.length) {
      showBanner(tk('err_edit_empty',
        'В этом прогоне не осталось клипов: похоже, срок хранения вышел.'));
      return;
    }
    // Ручки оформления строятся по умолчаниям и границам с сервера; без них
    // панель «Заголовок» вышла бы пустой. Сразу после нарезки они давно
    // пришли, а здесь страница только что открылась.
    await titleMetaReady;
    if (!stillCurrent()) return;
    // Другой прогон — другие карточки: состояние ручек прошлого открытого
    // прогона держалось бы за его ключи и копилось бы от раза к разу.
    if (CURRENT_JOB !== jobId) {
      titleStyles.clear(); titleOff.clear(); clipVersions.clear(); colorGrades.clear();
      subtitleStates.clear(); bakedDecor.clear();
    }
    CURRENT_JOB = jobId;
    CURRENT_RUN_ID = data.run_id || null;
    // История показывает только законченные прогоны. Колоды здесь нет, и
    // удаление в этом окне выключено (manageAllowed), но состояние — честное.
    settleRun(data);
    // Какой формат заказывали, ответ не говорит; «9:16 не вышло» имеет смысл,
    // только если вертикаль у прогона вообще есть.
    LAST_VERTICAL = clips.some(c => c.vertical_url || isNativeVertical(c)) ? 'auto' : 'off';
    RENDERED_CLIPS = clips.length;
    renderClips(clips);
    // Ключ карточки — хэш того же candidate_id (clipDomKey), а в режиме двух
    // топов перед ним стоит источник: берём первую карточку этого момента.
    const hash = clipDomKey({ candidate_id: candidateId }, 0);
    const key = (candidateId && STAGE_KEYS.find(k => k === hash || k.endsWith('-' + hash)))
      || STAGE_KEYS[0];
    openStage(key);
    // «Скачать» в истории у клипа без вшитого оформления (этап 6): «Сначала
    // подредактировать» открывает вкладку правки, «Вшить и скачать» —
    // прожиг того, что окно показывает, и файл по готовности.
    const card = stageCard(key);
    if (card && intent === 'edit') openDecorTab(card, firstUnbakedTab(card));
    else if (card && intent === 'burn') burnAndDownload(card, currentTr());
  }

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

  function onAccountChange(event) {
    if (disposed) return;
    const email = event?.detail?.account?.email || null;
    if (email === activeAccountEmail) return;
    activeAccountEmail = email;
    accountEpoch += 1;
    // The previous account's in-flight submission no longer owns this form.
    startRequestInFlight = false;
    if (!ON_FORM) return;
    if (poller) clearInterval(poller);
    poller = null;
    CURRENT_JOB = null;
    CURRENT_RUN_ID = null;
    stopJobClock();
    resetRunView({});
    hide('status-section');
    if ($('cancelBtn')) $('cancelBtn').style.display = 'none';
    $('startBtn').disabled = pilotHealthNeedsWatch();
    if (email) resumeWithRetry();
  }
  const accountEpochAtLoad = accountEpoch;
  window.addEventListener('peakclip:account', onAccountChange);
  loadAccount().then(account => {
    if (disposed || accountEpochAtLoad !== accountEpoch) return;
    activeAccountEmail = account?.email || null;
    if (ON_FORM && activeAccountEmail) resumeWithRetry();
  });

  // Вкладка истории открывает окно правки этим вызовом (ClipHistoryTab).
  return {
    openRunForEditing,
    dispose() {
      disposed = true;
      stopPilotPauseWatch();
      document.removeEventListener('visibilitychange', onPilotPauseVisibilityChange);
      if (poller) clearInterval(poller);
      poller = null;
      clearInterval(jobClock);
      jobClock = null;
      window.removeEventListener('peakclip:account', onAccountChange);
    },
  };
}

/* Протухшая ссылка у открытой вкладки.

   Подписанная ссылка живёт 15 минут, а страницу держат открытой часами.
   Играющее видео доигрывает, но перемотка или повтор делают новый запрос — и
   хранилище отвечает отказом. Плеер в этот момент получает событие error;
   тогда просим у сервера свежую ссылку на этот же файл и продолжаем с того же
   места. После временного отказа API или новой ссылки разрешаем повтор. */
function refreshExpiredMedia(event) {
  const player = event.target;
  if (!(player instanceof HTMLVideoElement)) return;
  const fileId = player.dataset.fileId;
  if (!fileId || player.dataset.refreshed === '1') return;
  player.dataset.refreshed = '1';
  const at = player.currentTime || 0;
  fetch('/api/clips/' + encodeURIComponent(fileId) + '/url')
    .then((response) => {
      if (response.ok) return response.json();
      delete player.dataset.refreshed;
      return null;
    })
    .then((data) => {
      if (!data || !data.url) {
        delete player.dataset.refreshed;
        return;
      }
      const clearRefreshMark = () => { delete player.dataset.refreshed; };
      const clearOnLoad = () => {
        player.removeEventListener('error', clearOnError);
        clearRefreshMark();
      };
      const clearOnError = () => {
        player.removeEventListener('loadeddata', clearOnLoad);
        clearRefreshMark();
      };
      // Keep retrying if the replacement URL also fails. Once it loads, a
      // later expiration may trigger another refresh as usual.
      player.addEventListener('loadeddata', clearOnLoad, { once: true });
      player.addEventListener('error', clearOnError, { once: true });
      player.src = data.url + '#t=' + Math.max(0.1, at);
    })
    .catch(() => { delete player.dataset.refreshed; });
}
// Ошибки медиа не всплывают, поэтому слушаем на погружении.
document.addEventListener('error', refreshExpiredMedia, true);

/* Свежая подписанная ссылка на файл, который играет плеер карточки.

   Ссылка в карточке живёт 15 минут, а окно клипа держат открытым часами.
   Плеер обновляет её сам по ошибке загрузки (refreshExpiredMedia), а
   скачивание раньше брало то, что лежало в href: хранилище отвечало
   «Request has expired», и человеку открывалась страница с XML. Главная
   «Скачать» качает тот же файл, что играет плеер, — его id и спрашиваем. */
async function freshDownloadUrl(btn) {
  if (!btn.classList.contains('clip__download')) return null;
  const card = btn.closest('.clip');
  const player = card && card.querySelector('.clip__player');
  const fileId = player && player.dataset.fileId;
  if (!fileId) return null;   // локальный инструмент: ссылки не подписаны и не протухают
  try {
    const res = await fetch('/api/clips/' + encodeURIComponent(fileId) + '/url');
    if (!res.ok) return null;
    const data = await res.json();
    return data && data.url ? data.url : null;
  } catch {
    return null;
  }
}

// Принудительное скачивание медиафайла вместо открытия в новой вкладке.
// initLegacy зовут при каждом заходе на главную и в историю, а document
// живёт дольше: без снятия прежнего обработчика один клик качал файл столько
// раз, сколько раз открывали страницу.
if (downloadClickHandler) document.removeEventListener('click', downloadClickHandler);
downloadClickHandler = (event) => {
  const btn = event.target.closest('.clip__download, a[download]');
  if (!btn || !btn.href) return;
  if (btn.href.startsWith('blob:') || btn.href.startsWith('data:')) return;
  // Сервер проверяет владельца и делает 307 на свежую ссылку с attachment.
  // Пусть браузер скачает её напрямую, без загрузки всего MP4 в память JS.
  if (btn.origin === location.origin && /^\/api\/clips\/[^/]+\/download$/.test(btn.pathname)) return;

  event.preventDefault();
  event.stopPropagation();
  if (downloadGate && downloadGate(btn)) return;
  startDownload(btn);
};
document.addEventListener('click', downloadClickHandler);

function startDownload(btn) {
  // downloadName живёт внутри initLegacy, а этот код — снаружи: имя без
  // атрибута download берём из адреса.
  const filename = btn.getAttribute('download')
    || decodeURIComponent(String(btn.href).split('?')[0].split('/').pop() || 'clip.mp4');
  const prevText = btn.innerHTML;
  btn.style.pointerEvents = 'none';
  btn.style.opacity = '0.7';

  freshDownloadUrl(btn)
    .then((fresh) => {
      if (fresh) btn.href = fresh;
      return forceDownload(fresh || btn.href, filename);
    })
    .finally(() => {
      btn.style.pointerEvents = '';
      btn.style.opacity = '';
      btn.innerHTML = prevText;
    });
}


