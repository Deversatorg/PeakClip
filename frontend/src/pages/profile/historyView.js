/* Раскладка истории: что показать, в каком порядке и что сосчитать.

   Чистые функции без DOM и без React — их проверяет app/tests/test_account_ui.cjs.

   Удаляемое не выбрасывается из раскладки, а помечается `gone`. Карточка
   стоит в разметке, пока идут пять секунд «Отменить», и схлопывается по CSS:
   если бы она исчезала из списка, соседи прыгали бы на её место скачком, а
   «Отменить» возвращало бы её так же резко. Счётчики при этом её уже не
   видят — для человека она удалена с момента нажатия.

   Закрепление и избранное разведены по уровням (решение 2026-10-05):
   закреплённая нарезка стоит в блоке «Закреплено» над датами, звезда —
   отметка клипа, по ней работает фильтр «Избранное». */

import { groupByDay } from './format.js';

export const ALL = 'all';

/* Ключ клипа на странице: ключ клипа на сервере совпадает у двух прогонов
   одной записи (имя файла), поэтому перед ним стоит прогон. */
export function clipRef(runId, key) {
  return `${runId}:${key}`;
}

/* Отметки, нажатые на странице, поверх ответа сервера. Нажатие видно сразу, а
   не через круг до сервера; если сервер откажет, отметка просто снимается из
   `pins` / `favs`, и карточка возвращается к тому, что сказал сервер.

   `rates` — оценки беты (ClipVote.jsx), уже подтверждённые сервером:
   {rating, over}. Строка клипа живёт, только пока нарезка раскрыта, и без
   них свёрнутая и снова раскрытая нарезка показала бы оценку из прошлого
   ответа истории. `over` — что говорил тот ответ: оценка заменяет ровно его.
   Ответ с чем-то другим — новее (оценку поменяли в окне клипа), и прав он. */
export function applyMarks(runs, pins = new Map(), favs = new Map(), rates = new Map()) {
  if (!pins.size && !favs.size && !rates.size) return runs;
  return runs.map((run) => {
    const pin = pins.get(run.runId);
    const clips = (run.clips || []).map((clip) => {
      const ref = clipRef(run.runId, clip.key);
      const fav = favs.get(ref);
      const next = fav === undefined || fav === clip.favorite ? clip : { ...clip, favorite: fav };
      const rate = rates.get(ref);
      return rate && sameRating(clip.rating, rate.over) && !sameRating(rate.rating, rate.over)
        ? { ...next, rating: rate.rating } : next;
    });
    return { ...run, ...(pin || {}), clips };
  });
}

/* Оценки сравниваются по содержимому: каждый ответ — новые объекты. */
export function sameRating(a, b) {
  return JSON.stringify(a || null) === JSON.stringify(b || null);
}

/* Отметки, которые сервер уже подтвердил новым ответом, — больше не нужны. */
export function settledMarks(runs, pins, favs, rates = new Map()) {
  const byId = new Map(runs.map((run) => [run.runId, run]));
  const clipOf = (ref) => {
    const sep = ref.indexOf(':');
    const run = byId.get(ref.slice(0, sep));
    return run && (run.clips || []).find((c) => c.key === ref.slice(sep + 1));
  };
  const nextPins = new Map([...pins].filter(([runId, pin]) => {
    const run = byId.get(runId);
    return run && !!run.pinned !== pin.pinned;
  }));
  const nextFavs = new Map([...favs].filter(([ref, favorite]) => {
    const clip = clipOf(ref);
    return clip && !!clip.favorite !== favorite;
  }));
  // Оценка нужна, пока ответ истории всё ещё говорит то, что она заменила.
  const nextRates = new Map([...rates].filter(([ref, rate]) => {
    const clip = clipOf(ref);
    return clip && sameRating(clip.rating, rate.over) && !sameRating(rate.rating, rate.over);
  }));
  return { pins: nextPins, favs: nextFavs, rates: nextRates };
}

/* Звёзды во всей истории — число на фильтре «Избранное». Фильтры площадки и
   метода его не трогают: звезда — отметка клипа, а не результат поиска. */
export function countFavorites(runs, goneRuns = new Set(), goneClips = new Set()) {
  let total = 0;
  for (const run of runs) {
    if (goneRuns.has(run.runId)) continue;
    for (const clip of run.clips || []) {
      if (clip.favorite && !goneClips.has(clipRef(run.runId, clip.key))) total += 1;
    }
  }
  return total;
}

/* Сама раскладка.

   favoritesOnly — только клипы со звездой и нарезки, где они есть. Снятая в
   этом режиме звезда не уносит клип из списка сразу (`keepClips`): иначе
   промах мимо звезды стоил бы клипа, которого больше не видно и не вернуть.
   Он уходит, когда фильтр переключат.

   Возвращает { pinned, days, runs, clips, pinnedGone }: `runs` и `clips` —
   сколько видно человеку (без удаляемых), `pinnedGone` — весь блок
   закреплённых удаляется, и его заголовок схлопывается вместе с ним. */
export function arrangeHistory(runs, {
  platform = ALL, method = ALL, favoritesOnly = false,
  goneRuns = new Set(), goneClips = new Set(), keepClips = new Set(),
} = {}) {
  const shown = [];
  for (const run of runs) {
    if (platform !== ALL && run.platform !== platform) continue;
    if (method !== ALL && run.reranker !== method) continue;
    let clips = run.clips || [];
    if (favoritesOnly) {
      clips = clips.filter((clip) => clip.favorite || keepClips.has(clipRef(run.runId, clip.key)));
      if (!clips.length) continue;
    }
    const live = clips.filter((clip) => !goneClips.has(clipRef(run.runId, clip.key)));
    // В «Избранном» нарезка без оставшихся клипов схлопывается целиком: пустая
    // карточка там ничего не значит.
    const gone = goneRuns.has(run.runId) || (favoritesOnly && !live.length);
    shown.push({ ...run, clips, gone, liveClips: gone ? 0 : live.length });
  }

  const pinned = shown.filter((run) => run.pinned)
    .sort((a, b) => String(b.pinnedAt || '').localeCompare(String(a.pinnedAt || '')));
  const days = groupByDay(shown.filter((run) => !run.pinned))
    .map((day) => ({ ...day, gone: day.runs.every((run) => run.gone) }));
  const live = shown.filter((run) => !run.gone);
  return {
    pinned,
    pinnedGone: pinned.every((run) => run.gone),
    days,
    runs: live.length,
    clips: live.reduce((sum, run) => sum + run.liveClips, 0),
  };
}

/* Идущий прогон (план 2026-10-07).

   Сервер отдаёт его отдельно от истории — полем `active`: в счётчики, очистку
   и закрепление он не входит. На экране же он стоит среди нарезок, первым в
   своём дне, и клипы появляются в нём по мере нарезки. Здесь — чистые
   расчёты для его карточки. */

/* Список для раскладки: идущий прогон поверх законченных. Дубль по runId
   возможен на стыке «прогон закончился» — история уже знает его законченным,
   а опрос ещё нет; законченный вариант правдивее. */
export function withActive(runs, active) {
  if (!active || runs.some((run) => run.runId === active.runId)) return runs;
  return [active, ...runs];
}

// Этап прогона — теми же словами, что шаги на главной.
const STAGE_KEYS = {
  resolving: ['step_info', 'Информация об источнике'],
  scanning: ['step_scan', 'Скан чата'],
  scoring: ['step_score', 'Оценка'],
  refining: ['step_refine', 'Уточнение'],
  moments: ['step_refine', 'Уточнение'],
  cutting: ['step_cut', 'Нарезка'],
  done: ['step_done', 'Готово'],
};

/* Подпись хода прогона: [ключ словаря, запасной текст]. */
export function liveStage(run) {
  const live = run.live || {};
  if (live.stale) return ['hist_live_stale', 'Похоже, нарезка прервалась'];
  if (live.queued) return ['status_queued', 'В очереди…'];
  if (live.stage === 'scanning' && run.platform === 'youtube') {
    return ['step_scan_youtube', 'Анализ видео'];
  }
  return STAGE_KEYS[live.stage] || STAGE_KEYS.resolving;
}

/* Сколько клипов в этом прогоне будет. Пока нарезка не началась, известно
   только, сколько заказали; на нарезке — сколько моментов реально режется
   (их бывает меньше: запись короткая или моментов не нашлось). */
export function liveTotal(run) {
  const live = run.live || {};
  const cutting = live.cutting && Number(live.cutting.total);
  return cutting > 0 ? cutting : Math.max(0, Number(live.expected) || 0);
}

/* «Клип 3 из 5» — только на нарезке: до неё считать нечего. */
export function liveCounter(run) {
  const live = run.live || {};
  if (live.stage !== 'cutting' || !live.cutting) return null;
  const total = liveTotal(run);
  if (!total) return null;
  const done = (run.clips || []).length;
  return { current: Math.min(total, Math.max(done + 1, Number(live.cutting.current) || 0)), total };
}

/* Заготовки «Режу клип N…» под готовыми клипами: видно, сколько ещё будет.
   У прервавшегося прогона заготовок нет — их никто не дорежет. */
export function livePlaceholders(run) {
  const live = run.live;
  if (!live || live.stale) return 0;
  return Math.max(0, liveTotal(run) - (run.clips || []).length);
}

/* Что сказать на пустом месте. Пустота бывает трёх видов, и у каждого свой
   ответ: «ещё ничего нет» зовёт нарезать первую запись, «история пуста» —
   подтверждает, что удалённое удалено, «в избранном пусто» — объясняет звезду.

   `runs` — нарезок в ответе сервера, `live` — из них не удаляемых сейчас (по
   всей истории, без фильтров площадки и метода: те дают «ничего не подошло»,
   а не пустоту), `shown` — нарезок на экране после всех фильтров, `emptied` —
   историю опустошили в этом заходе. В «Избранном» пусто, только если нет ни
   звёзд, ни клипов на экране: клип, у которого звезду сняли прямо здесь, ещё
   стоит, и надпись «пусто» рядом с ним была бы неправдой. */
export function emptyKind({ runs, live, shown = 0, favoritesOnly, favorites, emptied }) {
  if (favoritesOnly) return favorites || shown ? null : 'favorites';
  if (live > 0) return null;
  return emptied || runs > 0 ? 'emptied' : 'fresh';
}

/* Форма слова при числе: 1 нарезка, 2 нарезки, 5 нарезок. Формы — по
   правилам языка (Intl.PluralRules), сами слова — из словаря. */
export function pluralForm(count, lang = 'ru') {
  try {
    return new Intl.PluralRules(lang).select(count);
  } catch {
    return count === 1 ? 'one' : 'other';
  }
}

/* «12 нарезок», «1 клип» — число со словом в нужной форме.

   Словарь держит формы ключами `<base>_one|few|many|other`. По-русски форма —
   по русским правилам; на остальных языках экраны аккаунта отвечают
   английским (useI18n), и форма — английская: польские правила выбрали бы
   few, которого в английском словаре нет, и подпись съехала бы на русскую. */
export function countText(t, lang, count, base, forms) {
  const form = (lang === 'ru' || lang === 'pl') ? pluralForm(count, lang) : (count === 1 ? 'one' : 'other');
  const fallback = forms[form] || forms.other || '';
  const locale = lang === 'ru' ? 'ru-RU' : (lang === 'pl' ? 'pl-PL' : 'en-US');
  return t(`${base}_${form}`, fallback)
    .replace('{n}', Number(count).toLocaleString(locale));
}

/* Ключи localStorage, которые legacy.js заводит на клип прогона: выбранная
   музыка и вставка (peakclip:music|footage:<прогон>:<кандидат>). Удалённой
   нарезке они не нужны, а копились бы в браузере навсегда. */
export function storedKeysFor(keys, runId, candidateId = '') {
  const prefixes = ['music', 'footage'].map((kind) =>
    `peakclip:${kind}:${runId}:` + candidateId);
  return keys.filter((key) => prefixes.some((prefix) =>
    candidateId ? key === prefix : key.startsWith(prefix)));
}
