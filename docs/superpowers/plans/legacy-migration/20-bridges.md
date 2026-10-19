# Мосты legacy.js: window, слушатели, события, id, хранилище (на ba9d7c0)

Источник: `frontend/src/legacy.js`. В HEAD (c2bda68) файл тот же, что в ba9d7c0 (один и тот же blob `ed6263224b79c53a2c4fbdb5f28feca5cb3182ad`): коммит c2bda68 меняет только документацию. Номера строк — по `legacy.js`, если не указан другой файл. Тело `initLegacy` (строки 83–10585) выполняется при каждом вызове: главная (`LandingPage.jsx:24`) и вкладка истории (`ClipHistoryTab.jsx:120`). Поиск — по `frontend/src` и `frontend/public`; `dist/` в `.gitignore` и не учитывался. Только факты из кода.

## 1. window.* присваивания

Записей: **18** (17 имён из списка задачи и `updateDynamicI18n`, которого в списке не было). В `legacy.js` присвоены 17 имён (строки 838, 1332, 2786, 10566–10580); `heroStageReset` присваивается в `HeroStage.jsx`.

| Имя | Где присвоено | Где объявлено в legacy.js | Кто читает или вызывает внутри legacy.js | Кто снаружи (frontend/src, frontend/public) |
|---|---|---|---|---|
| CLIP_STORE | :10576 | const, :50 (Map) | :3050, 3051, 3052, 3054, 3055, 3085, 3092, 3093, 3099, 3100, 3107, 3108, 3114, 3115 | нет |
| applyBurnResult | :10571 | function, :9514 | вызовы :9008, :9749 | нет |
| applyFramingResult | :10572 | function, :8994 | вызовы :8768, :8977 | нет |
| applyPreset | :10569 | function, :696 | вызов :867 (кнопки пресетов) | нет |
| burnSingleCard | :10580 | function, :9682 | вызовы :6476, :6513, :9412, :9876 | нет |
| cancelCurrentJob | :10567 | function, :10068 | нет | `RunTool.jsx:757` — кнопка `#cancelBtn`: `window.cancelCurrentJob && window.cancelCurrentJob()` |
| heroStageReset | не в legacy.js: `HeroStage.jsx:68` (в useEffect), снимается `HeroStage.jsx:86` (`delete window.heroStageReset`) | — | `:10433` (`typeof window.heroStageReset === 'function'` в setPageSource) | только legacy.js |
| isNonEmptyString | :10575 | function, :3015 | вызовы :3020, 9518, 9519, 9520, 9542, 9543, 9575, 9576, 9584, 9585 | нет |
| isValidClipUrl | :10574 | function, :3019 | вызовы :3064, 3074, 3078, 3094, 3101, 3109, 3116, 3129, 5243, 5245, 6438, 8721, 8724, 8734, 8735, 8940, 8943, 9004, 9522, 9698, 9701, 9711, 9712 (23 места) | нет |
| onYouTubeIframeAPIReady | :1332 (внутри `seqEnsurePlayerApi`, :1328) | не объявлено; предыдущее значение читается в :1331 и вызывается в :1334 | — | внешний скрипт YouTube (`https://www.youtube.com/iframe_api`, подключается в :1339); других чтений в src/public нет |
| recoverClipUrl | :10573 | function, :3059 | вызовы :8722, 8941, 9005, 9522, 9699 | нет |
| renderStudio | :10570 | function, :413 | вызовы :639, 712, 721, 725, 726, 728, 730, 841, 847, 863 | нет |
| rerenderSingleFraming | :10578 | async function, :8712 | вызов :8706 | нет |
| setPageSource | :10568 (и отдельно `Hero.jsx:31`: `window.setPageSource = …`, без удаления) | function, :10416 | вызовы :10320 (смена источника), :10446 (клик по рубильнику) | не читается; `Hero.jsx:31` только присваивает, кто выиграет, зависит от порядка монтирования |
| startJob | :10566 | async function, :1665 | вызовы :885 (Enter в поле url), :890 (Ctrl/Meta+Enter в form-section) | `RunTool.jsx:739` — кнопка `#startBtn`: `window.startJob && window.startJob()`; `quotaForm.js:55` — только комментарий |
| storeClipData | :10577 | function, :3028 | вызов :6782 | нет |
| switchCardVersion | :10579 | async function, :8934 | вызов :8931 | нет |
| updateDynamicI18n (не было в списке) | :838 (`window.updateDynamicI18n = function`) и :2786 (обёртка) | не объявлено; предыдущее значение сохраняется в :2785 (`_origUpdateDynamicI18n`) и вызывается обёрткой | :2785 | `public/i18n.js:5673`: `if (window.updateDynamicI18n) window.updateDynamicI18n();` |

Все присваивания выполняются при каждом вызове `initLegacy`; для 10566–10580 это блок `if (typeof window !== 'undefined')` в конце функции.

## 2. Слушатели addEventListener на document и window

Записей: **32** строки `addEventListener` (8 на window, 24 на document). Для всех, кроме отмеченных «нет», есть парный `removeEventListener` в legacy.js (до новой регистрации или в момент отписки). Строки 9948–9952, 9961–9964, 9973–9976 и 10010/10018 регистрируют массивы обработчиков или события из `FOOTAGE_MEDIA_EVENTS` (:5846, 8 событий) и `FOOTAGE_HOVER_EVENTS` (:10013, 4 события).

| Строка | Цель | Событие | Обработчик | Снимается (removeEventListener) | Где зарегистрирован |
|---|---|---|---|---|---|
| 661 | window | peakclip:devmode | devModeHandler | да, :657 (до новой регистрации) | тело initLegacy |
| 667 | window | peakclip:account | stagedAccountHandler | да, :663 | тело initLegacy |
| 920 | window | scroll (passive) | onTick | да, :914 (в check(), когда не осталось `.reveal`) | IIFE reveals (:900–923), тело initLegacy |
| 921 | window | resize | onTick | да, :915 | IIFE reveals |
| 1270 | window | pointerup | анонимная стрелка | **нет** | IIFE initSeqTimelineInteraction (:1229–1303), тело initLegacy |
| 1277 | window | pointercancel | анонимная стрелка | **нет** | IIFE initSeqTimelineInteraction |
| 9981 | window | resize | laneResizeHandler | да, :9979 | тело initLegacy |
| 10495 | window | peakclip:account | runAccountHandler | да, :10477 | тело initLegacy |
| 1905 | document | visibilitychange | runVisibilityHandler | да, :1901 (только при следующем watchRun; при остановке не снимается) | watchRun (:1883), тело initLegacy |
| 9917 | document | click | обработчик из clipClickHandlers (forEach) | да, :9908 | тело initLegacy |
| 9948 | document | pointerover | railHoverHandlers[0] | да, :9940 | тело initLegacy |
| 9949 | document | focusin | railHoverHandlers[1] | да, :9941 | тело initLegacy |
| 9950 | document | pointerleave (capture) | railHoverHandlers[2] | да, :9942 | тело initLegacy |
| 9951 | document | focusout (capture) | railHoverHandlers[3] | да, :9943 | тело initLegacy |
| 9952 | document | pointermove | railHoverHandlers[4] | да, :9944 | тело initLegacy |
| 9961 | document | pointerdown | cropPointerHandlers[0] | да, :9955 | тело initLegacy |
| 9962 | document | pointermove | cropPointerHandlers[1] | да, :9956 | тело initLegacy |
| 9963 | document | pointerup | cropPointerHandlers[2] | да, :9957 | тело initLegacy |
| 9964 | document | pointercancel | cropPointerHandlers[2] | да, :9958 | тело initLegacy |
| 9973 | document | pointerdown | lanePointerHandlers[0] | да, :9967 | тело initLegacy |
| 9974 | document | pointermove | lanePointerHandlers[1] | да, :9968 | тело initLegacy |
| 9975 | document | pointerup | lanePointerHandlers[2] | да, :9969 | тело initLegacy |
| 9976 | document | pointercancel | lanePointerHandlers[2] | да, :9970 | тело initLegacy |
| 9986 | document | input | clipInputHandlers (forEach) | да, :9983 | тело initLegacy |
| 9990 | document | change | clipChangeHandlers (forEach) | да, :9988 | тело initLegacy |
| 9995 | document | keydown | clipKeydownHandlers (forEach) | да, :9992 | тело initLegacy |
| 9999 | document | timeupdate (capture) | clipTimeupdateHandler | да, :9997 | тело initLegacy |
| 10003 | document | pause (capture) | clipPauseHandler | да, :10001 | тело initLegacy |
| 10010 | document | 8 событий из FOOTAGE_MEDIA_EVENTS (capture) | footageMediaHandler | да, :10007 | тело initLegacy |
| 10018 | document | 4 события из FOOTAGE_HOVER_EVENTS | footageHoverHandler | да, :10015 | тело initLegacy |
| 10614 | document | error (capture) | refreshExpiredMedia | **нет** (регистрация один раз) | уровень модуля (вне initLegacy) |
| 10649 | document | click | downloadClickHandler | да, :10638 (на уровне модуля, один раз) | уровень модуля (вне initLegacy) |

Без снятия: строки 1270 и 1277. Они лежат в IIFE, который выполняется при каждом вызове `initLegacy`; его единственная защита — выход, если нет `#seqTrack` или `#seqMarker` (:1230–1231), то есть защиты от повторного входа нет. Других `removeEventListener` для этих событий в legacy.js нет, так что при повторных заходах на главную, где есть эти элементы, слушатели накапливаются. Строка 10614 регистрируется один раз на уровне модуля.

## 3. CustomEvent с именами peakclip:*

Записей: **7** имён событий. Все отправки — `window.dispatchEvent(new CustomEvent(…))`.

| Событие | Отправляет | Слушает (строка; снятие) |
|---|---|---|
| peakclip:devmode | `src/useDevMode.js:22` (detail `{ on }`) | `AccountChip.jsx:70` (:71); `TopNav.jsx:56` (:61); `ProfilePage.jsx:99` (:102); `quotaForm.js:230` (:228); `useDevMode.js:32` (:33); `legacy.js:661` (:657) |
| peakclip:account | `src/useAccount.js:58` (константа `ACCOUNT_EVENT = 'peakclip:account'`, useAccount.js:20) | `useAccount.js:113` (:114); `quotaForm.js:222` (:220); `legacy.js:667` (:663); `legacy.js:10495` (:10477) |
| peakclip:lang | `public/i18n.js:5679` (вне src; detail `{ lang }`) | `useI18n.js:31` (:32; константа `LANG_EVENT`, useI18n.js:16); `quotaForm.js:226` (:224) |
| peakclip:need-account | `legacy.js:1662` | `Layout.jsx:43` (:44) |
| peakclip:run | `legacy.js:1964` (detail `{ jobId, active }`); `ProfilePage.jsx:132` (detail `{ jobId, active: false }`) | `useRunActive.js:62` (:69) |
| peakclip:platform | `legacy.js:10434` (detail `{ platform }`) | `Hero.jsx:28` (:45) |
| peakclip:open-auth | `src/components/auth/openAuth.js:15` (константа `OPEN_AUTH_EVENT`, openAuth.js:8) | `Layout.jsx:52` (:53) |

Ключи вида `peakclip:job-attempt:`, `peakclip:watchRun`, `peakclip:subs|music|footage:…` — это ключи хранилища, а не события; они в раздел 5.

## 4. id элементов, которые ищет legacy.js

Записей: **137** id. Из них **125** — литеральные (прямые вызовы `$('…')`, `getElementById('…')`, `querySelector(All)('#…')`, включая составные `#id …`, а также `closest('#…')`, `show('…')`, `hide('…')`; таблица A) и **12** — до которых legacy.js доходит через массивы, конфиг или атрибут `aria-controls` (таблица B). Все 137 определены в `frontend/src`; ни одного нигде не определённого id нет. В столбце «ссылок» — число прямых вызовов в legacy.js (строки указаны в legacy.js); ссылки через массивы и конфиг перечислены в примечаниях.

### A. Литеральные id (125)

| id | Где определён | Ссылок | Строки в legacy.js |
|---|---|---|---|
| audioLanguage | RunTool.jsx:103 | 4 | 1497, 1513, 1513, 1522 |
| banner | RunTool.jsx:16 | 2 | 270, 277 |
| barFill | RunTool.jsx:778 | 2 | 236, 255 |
| cancelBtn | RunTool.jsx:757 | 10 | 1886, 10069, 10127, 10127, 10240, 10240, 10262, 10262, 10489, 10489 |
| candidateCount | RunTool.jsx:519; TrainingPage.jsx:101 | 4 | 583, 1701, 1705, 1731 |
| candidateCountHint | RunTool.jsx:514 | 1 | 590 |
| clipAddBtn | RunTool.jsx:987 | 2 | 7172, 7915 |
| clipAddCount | RunTool.jsx:989 | 1 | 7653 |
| clipDeck | RunTool.jsx:1001 | 8 | 1844, 6885, 6950, 7155, 7160, 7342, 7435, 7554 |
| clipManageBar | RunTool.jsx:986 | 1 | 7170 |
| clipMoments | RunTool.jsx:1000 | 4 | 7751, 7758, 7768, 7843 |
| clipPickBtn | RunTool.jsx:996 | 5 | 7179, 7753, 7762, 7917, 7920 |
| clipStage | ClipStage.jsx:14 | 10 | 6943, 6991, 7033, 7078, 7090, 7292, 7362, 7725, 9933, 9935 |
| clipStageClose | ClipStage.jsx:59 | 1 | 7073 |
| clipStageCount | ClipStage.jsx:21 | 1 | 6959 |
| clipStageDelete | ClipStage.jsx:37 | 2 | 7165, 7899 |
| clipStageNext | ClipStage.jsx:52 | 1 | 7075 |
| clipStagePrev | ClipStage.jsx:45 | 1 | 7074 |
| clipStageReplace | ClipStage.jsx:29 | 2 | 7167, 7910 |
| clipToasts | legacy.js:7275 (создаётся в legacy.js) | 2 | 7272, 7290 |
| clips-section | RunTool.jsx:957 | 4 | 1828, 6776, 6776, 10272 |
| clipsCount | RunTool.jsx:968 | 1 | 2868 |
| clipsList | ClipStage.jsx:68 | 10 | 1843, 2630, 2790, 6383, 6892, 6947, 7043, 9863, 9886, 10274 |
| clipsVerdict | RunTool.jsx:972 | 5 | 2880, 2880, 2897, 6789, 6789 |
| delay | RunTool.jsx:365 | 3 | 454, 728, 1744 |
| delayBubble | RunTool.jsx:364 | 2 | 455, 456 |
| depthBox | RunTool.jsx:447 | 1 | 626 |
| dualCut | RunTool.jsx:505 | 3 | 496, 630, 672 |
| dualCutTgl | RunTool.jsx:504 | 1 | 631 |
| dubBox | RunTool.jsx:101 | 2 | 1496, 1520 |
| dynTgl | RunTool.jsx:304 | 2 | 928, 1420 |
| dynamicDuration | RunTool.jsx:305 | 3 | 1419, 1420, 1758 |
| facesWarn | RunTool.jsx:703 | 2 | 1611, 1628 |
| form-section | RunTool.jsx:19 | 2 | 89, 887 |
| ignoreEnd | RunTool.jsx:352 | 2 | 438, 1743 |
| ignoreStart | RunTool.jsx:342 | 2 | 438, 1742 |
| lenFill | RunTool.jsx:288 | 1 | 421 |
| lenMetric | RunTool.jsx:289 | 1 | 422 |
| log | RunTool.jsx:940; ComparePage.jsx:144; TrainingPage.jsx:148 | 4 | 1869, 10232, 10233, 10233 |
| loreLine | RunTool.jsx:494 | 1 | 636 |
| loreStatus | RunTool.jsx:495 | 4 | 872, 876, 878, 1595 |
| maxDuration | RunTool.jsx:294; TrainingPage.jsx:109 | 4 | 420, 1082, 1165, 1737 |
| methodCard | RunTool.jsx:380 | 1 | 10348 |
| methodList | RunTool.jsx:387 | 1 | 659 |
| methodMl | RunTool.jsx:402 | 1 | 622 |
| methodMlReason | RunTool.jsx:413 | 1 | 1591 |
| methodMlWhy | RunTool.jsx:413 | 1 | 623 |
| methodNote | RunTool.jsx:492 | 2 | 605, 606 |
| mlModelBox | RunTool.jsx:532 | 4 | 517, 533, 541, 665 |
| mlModelWhy | RunTool.jsx:548 | 2 | 550, 551 |
| modeContainer | RunTool.jsx:167 | 1 | 10341 |
| momentsAxis | RunTool.jsx:907 | 2 | 1831, 2442 |
| momentsCount | RunTool.jsx:824 | 2 | 2505, 2674 |
| momentsCursor | RunTool.jsx:900 | 2 | 2723, 2747 |
| momentsCursorLevel | RunTool.jsx:903 | 1 | 2733 |
| momentsCursorTime | RunTool.jsx:902 | 1 | 2732 |
| momentsFrame | RunTool.jsx:881 | 2 | 2397, 2710 |
| momentsKeyCurve | RunTool.jsx:868 | 1 | 2356 |
| momentsLede | RunTool.jsx:863 | 1 | 2355 |
| momentsNext | RunTool.jsx:918 | 1 | 2606 |
| momentsOpen | RunTool.jsx:927 | 2 | 2641, 2774 |
| momentsPlot | RunTool.jsx:897 | 2 | 1833, 2443 |
| momentsPrev | RunTool.jsx:911 | 1 | 2605 |
| momentsRail | RunTool.jsx:859 | 4 | 2485, 2706, 2707, 2755 |
| momentsReadout | RunTool.jsx:926 | 2 | 1832, 2590 |
| momentsSpot | RunTool.jsx:882 | 1 | 2521 |
| momentsTitle | RunTool.jsx:862 | 1 | 2354 |
| momentsTrack | RunTool.jsx:899 | 5 | 1830, 2396, 2441, 2515, 2716 |
| ollamaStatus | RunTool.jsx:426 | 2 | 1586, 1588 |
| optModeClip | RunTool.jsx:199 | 1 | 10343 |
| optModeSeq | RunTool.jsx:183 | 1 | 10342 |
| optRawHint | RunTool.jsx:649 | 1 | 10367 |
| plot-section | RunTool.jsx:1013 | 2 | 1829, 10021 |
| plotImg | RunTool.jsx:1018 | 1 | 10022 |
| qualityGroup | RunTool.jsx:613 | 2 | 10358, 10362 |
| refreshLore | RunTool.jsx:496 | 2 | 869, 870 |
| resOpts | RunTool.jsx:566 | 2 | 687, 742 |
| runActions | RunTool.jsx:738 | 1 | 10299 |
| runNote | RunTool.jsx:783 | 2 | 1975, 10165 |
| seqCursorTime | RunTool.jsx:237 | 3 | 1016, 1029, 1195 |
| seqDetail | RunTool.jsx:247 | 2 | 1124, 1196 |
| seqDetailSegs | RunTool.jsx:250 | 1 | 1137 |
| seqDetailTicks | RunTool.jsx:252 | 1 | 1150 |
| seqHeat | RunTool.jsx:227 | 2 | 1042, 1194 |
| seqHint | RunTool.jsx:239 | 1 | 1181 |
| seqMarker | RunTool.jsx:229 | 3 | 1015, 1180, 1231 |
| seqPlayer | RunTool.jsx:218 | 1 | 1355 |
| seqPlayerThumb | RunTool.jsx:219 | 3 | 1348, 1365, 1384 |
| seqPlayerWrap | RunTool.jsx:216 | 1 | 1187 |
| seqSegs | RunTool.jsx:228 | 2 | 1097, 1193 |
| seqStart | RunTool.jsx:265 | 2 | 1003, 1757 |
| seqStartText | RunTool.jsx:260 | 9 | 1004, 1290, 1291, 1292, 1300, 1715, 1717, 1719, 1722 |
| seqSummary | RunTool.jsx:257 | 1 | 1163 |
| seqTicks | RunTool.jsx:236 | 2 | 1032, 1065 |
| seqTimelineBlock | RunTool.jsx:214 | 1 | 927 |
| seqTrack | RunTool.jsx:226 | 3 | 1179, 1223, 1230 |
| seqUseHereBtn | RunTool.jsx:221 | 1 | 1411 |
| seqYtApiScript | legacy.js:1338 (`tag.id`) | 1 | 1330 |
| sourceCredit | RunTool.jsx:728 | 4 | 1427, 1428, 1429, 1759 |
| sourceCreditHint | RunTool.jsx:731 | 2 | 10370, 10421 |
| stageDetail | RunTool.jsx:779 | 6 | 10034, 10035, 10037, 10046, 10064, 10065 |
| stagePct | RunTool.jsx:775 | 3 | 237, 10032, 10063 |
| stageText | RunTool.jsx:768 | 4 | 1870, 10031, 10062, 10218 |
| stageTime | RunTool.jsx:774 | 3 | 169, 1871, 2087 |
| startBtn | RunTool.jsx:739; ComparePage.jsx:121; TrainingPage.jsx:127 | 11 | 885, 888, 1573, 1781, 1791, 1825, 10041, 10239, 10261, 10365, 10488 |
| startError | RunTool.jsx:749 | 3 | 283, 339, 1547 |
| stats | RunTool.jsx:797 | 1 | 2113 |
| status-section | RunTool.jsx:754 | 15 | 183, 192, 1763, 1782, 1792, 1826, 2020, 2053, 10029, 10030, 10045, 10061, 10105, 10479, 10487 |
| stepScan | RunTool.jsx:790 | 1 | 10368 |
| steps | RunTool.jsx:788 | 1 | 2126 (`querySelectorAll('#steps li')`) |
| stripEnd | RunTool.jsx:331 | 2 | 446, 447 |
| stripStart | RunTool.jsx:329 | 2 | 444, 445 |
| stripTagA | RunTool.jsx:332 | 2 | 448, 450 |
| stripTagB | RunTool.jsx:333 | 2 | 449, 451 |
| studio | RunTool.jsx:25 | 1 | 10298 |
| subsWarn | RunTool.jsx:715 | 1 | 855 |
| tabPeaks | RunTool.jsx:812 | 2 | 2439, 2668 |
| tally | RunTool.jsx:274 | 1 | 418 |
| top | RunTool.jsx:279 | 8 | 417, 417, 581, 841, 846, 1081, 1700, 1730 |
| totalMetric | RunTool.jsx:317 | 1 | 452 |
| url | RunTool.jsx:95 | 12 | 884, 1469, 1476, 1477, 1521, 1539, 1540, 1541, 1542, 1673, 1678, 10336 |
| urlCue | RunTool.jsx:85 | 1 | 10338 |
| urlField | RunTool.jsx:94 | 3 | 1534, 1550, 1551 |
| whatCard | RunTool.jsx:163 | 1 | 10349 |
| whereCard | RunTool.jsx:323 | 1 | 10347 |

### B. Через массивы, конфиг и атрибуты (12)

| id | Где определён | Откуда legacy.js берёт id (строки legacy.js) |
|---|---|---|
| whatTitle | RunTool.jsx:269 | массив `['whatTitle', 'topRow', 'lenRow'].forEach(id => $(id) …)`, :10350 |
| topRow | RunTool.jsx:271 | то же, :10350 |
| lenRow | RunTool.jsx:285 | то же, :10350 |
| resLabel | RunTool.jsx:565 | конфиг `LOOK_GROUPS` (:768, поле `label`); `$(g.label)` :786 |
| qualityOpts | RunTool.jsx:615 | конфиг `LOOK_GROUPS` (:770, поле `opts`; `$(g.opts)` :785, `$(missing[0].opts)` :807); пара `[['qualityOpts', 'formatGroup'], …]` (:751, `$(fromId)` :753) |
| qualityLabel | RunTool.jsx:614 | конфиг `LOOK_GROUPS` (:770, поле `label`; :786) |
| vertOpts | RunTool.jsx:639 | конфиг `LOOK_GROUPS` (:773, поле `opts`; :785, :807); пара `['vertOpts', 'subsGroup']` (:751, `$(fromId)` :753) |
| vertLabel | RunTool.jsx:638 | конфиг `LOOK_GROUPS` (:773, поле `label`; :786) |
| formatGroup | RunTool.jsx:637 | конфиг `LOOK_GROUPS` (:773, поле `reveal`; `$(g.reveal)` :791); массив `groupsToReveal` (:709–711); `nextId` (:747, `$(nextId)` :748); пара (:751, `$(toId)` :754) |
| subsGroup | RunTool.jsx:711 | массив `groupsToReveal` (:709–711); пара (:751, `$(toId)` :754) |
| panePeaks | RunTool.jsx:851 | атрибут `aria-controls="panePeaks"` (RunTool.jsx:813) → `getElementById(tab.getAttribute('aria-controls'))`, :2671 |
| paneLog | RunTool.jsx:938 | атрибут `aria-controls="paneLog"` (RunTool.jsx:833) → :2671, :2688 |

### Примечания

- Id, которые есть в нескольких файлах: candidateCount, log, maxDuration, startBtn (дубли в ComparePage.jsx и TrainingPage.jsx). `initLegacy` импортируют только LandingPage.jsx (:7, вызов :24) и ClipHistoryTab.jsx (:4, вызов :120); ComparePage.jsx и TrainingPage.jsx legacy.js не используют.
- Id, которые задаёт сам legacy.js: `seqYtApiScript` (:1338) и `clipToasts` (:7275). Остальные — в JSX.
- Динамические ссылки, которые учтены выше, а не в таблицах: `$(id)`, `show(id)`, `hide(id)` (:263–265) — id приходят из вызовов; `$(k)` по ключам `PRESETS` (:361–371: top, maxDuration, ignoreStart, ignoreEnd, delay — все в A; `vertical` и `cutQuality` идут через `setRadio`/`radioValue`), :461, :463, :701–702; `$(btn.dataset.target)` (:717; значения data-target в RunTool.jsx — top, maxDuration, ignoreStart, ignoreEnd, candidateCount — все в A); массивы `$(id)` в :724–726 (top, candidateCount, maxDuration, ignoreStart, ignoreEnd — в A), :6981 (clipStagePrev, clipStageNext), :7572 (clipStageDelete, clipStageReplace).
- Шаблонные селекторы `#clipsList …` и `#clipDeck …` (:3011, :6931, :6937) используют id из A. Шаблон `aria-controls="clippanel-${key}"` (legacy.js:3988) задаёт семейство id без фиксированных имён; в счёт не входит.

## 5. Ключи localStorage и sessionStorage во frontend/src

Записей: **14** (11 ключей в localStorage, 3 в sessionStorage). Семейства `peakclip:subs|music|footage:<runId>:<candidate>` и `peakclip:job-attempt:<actor>` считаются по одной записи. Поиск — по `frontend/src`; запись `ui_lang` есть и в `public/i18n.js` (указано отдельно).

| Ключ | Хранилище | Значение (формат) | Объявлен | Чтение | Запись | Удаление | Примечание |
|---|---|---|---|---|---|---|---|
| `peakclip_dev_mode` | localStorage | строка `'1'` / `'0'` (режим разработчика) | legacy.js:480; useDevMode.js:5 (`DEV_MODE_KEY`) | legacy.js:653; useDevMode.js:8 | useDevMode.js:21 | нет | |
| `peakclip_source_credit` | localStorage | `'1'` / `'0'` (галочка «Указать автора») | legacy.js:1426 (`SOURCE_CREDIT_KEY`) | legacy.js:1427 | legacy.js:1429 | нет | |
| `ui_lang` | localStorage | строка кода языка, по умолчанию `'ru'` | useI18n.js:15 (`LANG_KEY`) | useI18n.js:20; Layout.jsx:95; LandingPage.jsx:18; quotaForm.js:35; legacy.js:684, 970, 1487, 1992, 2103, 2457, 2849, 7505, 10175, 10396, 10671 | вне src: `public/i18n.js:5626` | нет | в src только чтение |
| `peakclip_title_style` | localStorage | JSON — значения оформления заголовка | titleStyle.js:19 (`STORAGE_KEY`) | titleStyle.js:135 | titleStyle.js:57 | нет | |
| `peakclip_title_presets` | localStorage | JSON-массив пресетов (по умолчанию `'[]'`) | titleStyle.js:86 (`PRESETS_KEY`) | titleStyle.js:91 | titleStyle.js:107 | нет | |
| `peakclip:watchRun` | localStorage | JSON `{ job, owner }` — за каким прогоном ведётся слежение | legacy.js:81 (`WATCH_KEY`) | legacy.js:1942, 1949 | legacy.js:1935 | legacy.js:1943, 1952 | |
| `peakclip:subs:last` | localStorage | строка — последний выбранный стиль субтитров (`next.style`) | legacy.js:3701 (`SUB_LAST_KEY`) | legacy.js:3723 | legacy.js:3853 | нет | |
| `peakclip:subs:<runId>:<candidate>` | localStorage | JSON — состояние субтитров клипа | legacy.js:3740, 3750 (сборка ключа) | legacy.js:3751 | legacy.js:3827 | **нет** | при удалении клипа не чистится: `storedKeysFor` (historyView.js:243–247) и `forgetStored` (useHistoryActions.js:59–64) знают только music и footage |
| `peakclip:music:<runId>:<candidate>` | localStorage | JSON — выбранная музыка (pick) | legacy.js:4086 (`musicStoreKey`) | legacy.js:4094 | legacy.js:4106 | legacy.js:4107 (пустой выбор); при удалении клипа — useHistoryActions.js:61–62 | |
| `peakclip:footage:<runId>:<candidate>` | localStorage | JSON — состояние вставки (pick, burned) | legacy.js:5166 (`footageStoreKey`) | legacy.js:5180 | legacy.js:5195 | legacy.js:5196; при удалении клипа — useHistoryActions.js:61–62 | |
| `peakclip:job-attempt:<actor или anon>` | sessionStorage | JSON — попытка отправки запуска (защита от дубля) | jobRequests.js:2 (`PREFIX`), :55, :109 | jobRequests.js:59, :112 | jobRequests.js:79 | jobRequests.js:45, :65, :99 | |
| `peakclipReviewJob` | sessionStorage | строка — id задания сравнения моделей | comparison.js:59 | comparison.js:186 | comparison.js:59 | comparison.js:68 | |
| `peakclipReviewRun` | localStorage | строка — id прогона сравнения | comparison.js:66 | comparison.js:187 | comparison.js:66 | comparison.js:164, 181 | |
| `peakclipTrainingJob` | sessionStorage | строка — id задания обучения или превью | training.js:88 | training.js:191 | training.js:88 | training.js:106 | |

Итог: записей 14. Чистится только семейство music и footage (при удалении клипа); `peakclip:subs:*` остаётся в браузере. Ключ `ui_lang` в src только читается, пишет его `public/i18n.js:5626`.
