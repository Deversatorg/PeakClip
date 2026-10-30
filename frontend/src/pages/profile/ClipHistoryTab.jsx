import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { clipCountLabel, dayLabel, humanBytes, methodLabel } from './format';
import ClipStage from '../../components/ClipStage';
import Fold from './Fold';
import HistoryRun from './HistoryRun';
import HistoryEmpty from './HistoryEmpty';
import HistoryToasts from './HistoryToasts';
import ClearHistoryDialog from './ClearHistoryDialog';
import { PinIcon, StarIcon, TrashIcon } from './HistoryIcons';
import {
  ALL, applyMarks, arrangeHistory, clipRef, countFavorites, countText, emptyKind, withActive,
} from './historyView.js';
import { useHistoryActions } from './useHistoryActions';
import PilotFeedback from './PilotFeedback';

// The API omits signed URLs as soon as a file expires, before hourly cleanup
// removes its ID. An ID alone must not resurrect controls that lead to 404.
const clipRoute = (fileId, action, fallback) => fileId && fallback
  ? `/api/clips/${encodeURIComponent(fileId)}/${action}` : fallback;

/* История клипов.

   Нарезки по дням, свежие сверху; закреплённые — отдельным блоком над датами.
   Каждая нарезка — полоса с местом клипов в записи (HistoryRun.jsx).

   Действия (план 2026-10-05):
   - звезда у клипа и фильтр «Избранное» — отбор лучшего;
   - булавка у нарезки — держать её наверху, пока не открепят;
   - удаление нарезки или клипа — сразу, с «Отменить» на 5 секунд, как в окне
     прогона: действие частое, и окно на каждый клик приучило бы жать «Да» не
     читая;
   - «Очистить историю…» — в самом низу, после всех нарезок, вдали от частых
     действий, и только через окно подтверждения. */

const RUN_FORMS = { one: '{n} нарезка', few: '{n} нарезки', many: '{n} нарезок', other: '{n} нарезки' };
const CLIP_FORMS = { one: '{n} клип', few: '{n} клипа', many: '{n} клипов', other: '{n} клипа' };

/* Куда деть фокус клавиатуры, когда нажатая кнопка схлопнулась вместе с
   карточкой: на соседнюю карточку (следующую, у последней — предыдущую), а
   не в начало страницы. */
function focusNeighbour(button, selector, fallback) {
  const fold = button && button.closest(selector);
  if (!fold) return;
  const all = [...document.querySelectorAll(selector)]
    .filter((node) => node === fold || node.dataset.gone !== 'true');
  const at = all.indexOf(fold);
  const next = all[at + 1] || all[at - 1];
  const target = next && next.querySelector('a[href], button:not([disabled])');
  if (target) target.focus();
  else if (fallback) fallback.focus();
}

/* Фокус — на кнопку, которая переехала вместе с карточкой. Без прокрутки:
   закреплённая нарезка улетает в блок наверху, и страница не должна
   прыгать за ней — человек продолжает с того места, где был. */
function focusNow(selector) {
  const node = document.querySelector(selector);
  if (node) node.focus({ preventScroll: true });
}

function focusLater(selector) {
  requestAnimationFrame(() => focusNow(selector));
}

export default function ClipHistoryTab({ runs: serverRuns, total, storage, t, lang = 'ru',
                                         active = null, onStopRun, onEdited, onChanged }) {
  const [platform, setPlatform] = useState(ALL);
  const [method, setMethod] = useState(ALL);
  const [favoritesOnly, setFavoritesOnly] = useState(false);
  // Клипы, у которых сняли звезду прямо в «Избранном»: стоят до смены фильтра.
  const [keepClips, setKeepClips] = useState(() => new Set());
  const [clearOpen, setClearOpen] = useState(false);
  /* Клипы прогона свёрнуты, пока их не раскроют: в истории десятки прогонов,
     и развёрнутые по пять клипов каждый превращали её в простыню, где не
     найти нужную запись. Раскрытые запоминаются до ухода со страницы. */
  const [openRuns, setOpenRuns] = useState(() => new Set());
  /* В «Избранном» наоборот: нарезки раскрыты сразу (там важны сами клипы), но
     свернуть любую можно — вся карточка раскрывает и сворачивает, и щелчок,
     который ничего не делает, выглядел бы поломкой. */
  const [favClosed, setFavClosed] = useState(() => new Set());
  const favRef = useRef(favoritesOnly);
  useLayoutEffect(() => { favRef.current = favoritesOnly; }, [favoritesOnly]);
  const toggleRun = useCallback((runId) => {
    const flip = (prev) => {
      const next = new Set(prev);
      if (next.has(runId)) next.delete(runId); else next.add(runId);
      return next;
    };
    if (favRef.current) setFavClosed(flip); else setOpenRuns(flip);
  }, []);

  /* Идущий прогон (план 2026-10-07) стоит среди нарезок, первым в своём
     дне, но в счётчики, очистку и пустые состояния истории не входит: там
     только законченные. Поэтому два списка — законченные (runs) и то, что
     на экране (shownRuns). Звезду клипу идущего прогона ставить можно, и
     отметки страницы сверяются с обоими. */
  const withLive = useMemo(() => withActive(serverRuns, active), [serverRuns, active]);
  const actions = useHistoryActions({ runs: withLive, t, onChanged });
  const { goneRuns, goneClips } = actions;
  const runs = useMemo(() => applyMarks(serverRuns, actions.pins, actions.favs, actions.rates),
    [serverRuns, actions.pins, actions.favs, actions.rates]);
  const shownRuns = useMemo(() => applyMarks(withLive, actions.pins, actions.favs, actions.rates),
    [withLive, actions.pins, actions.favs, actions.rates]);

  /* Клипы идущего прогона раскрыты сразу: ради них вкладку и открыли —
     смотреть, как они появляются. Раскрытой карточка остаётся и после конца
     прогона: свернуть её — решение человека, а не таймера. */
  const seenLive = useRef(null);
  const activeId = active ? active.runId : null;
  useEffect(() => {
    if (!activeId || seenLive.current === activeId) return;
    seenLive.current = activeId;
    setOpenRuns((prev) => new Set(prev).add(activeId));
  }, [activeId]);

  // Serve files through the account-scoped clip endpoints when IDs are
  // available; retain legacy URLs only for older history records.
  const routedRuns = useMemo(() => shownRuns.map((run) => ({
    ...run,
    clips: run.clips.map((clip) => {
      const ids = clip.clipIds || {};
      const verticalPrimary = !!(clip.verticalUrl && clip.vertical && clip.vertical !== 'off');
      const primaryId = verticalPrimary ? ids.vertical : (ids.horizontal || ids.vertical);
      return {
        ...clip,
        url: clipRoute(ids.horizontal, 'open', clip.url),
        verticalUrl: clipRoute(ids.vertical, 'open', clip.verticalUrl),
        mainUrl: clipRoute(primaryId, 'open', clip.mainUrl || clip.verticalUrl || clip.url),
        downloadUrl: clipRoute(primaryId, 'download', clip.downloadUrl || clip.mainUrl || clip.verticalUrl || clip.url),
        thumb: clipRoute(ids.thumb, 'open', clip.thumb),
      };
    }),
  })), [shownRuns]);

  /* Правка клипа — в том же окне, что сразу после нарезки, но здесь, на
     месте: ClipStage стоит на странице всегда, а initLegacy без формы запуска
     поднимает только окно и его обработчики. После закрытия окна история
     перечитывается: новое название и вшитый файл должны быть видны сразу. */
  const editor = useRef(null);
  const editorModule = useRef(null);
  const editorLoad = useRef(null);
  const editorRequest = useRef(0);
  const mounted = useRef(true);
  const editedRef = useRef(onEdited);
  useEffect(() => { editedRef.current = onEdited; }, [onEdited]);
  useEffect(() => {
    mounted.current = true;
    const stage = document.getElementById('clipStage');
    const onClose = () => { if (editedRef.current) editedRef.current(); };
    if (stage) stage.addEventListener('close', onClose);
    return () => {
      mounted.current = false;
      editorRequest.current += 1;
      if (stage) stage.removeEventListener('close', onClose);
    };
  }, []);

  // intent: 'edit' — открыть на вкладке правки, 'burn' — вшить и скачать
  // (выбор у «Скачать» клипа, в который ничего не вшито).
  async function openEditor(runId, candidateId, intent = null) {
    const request = ++editorRequest.current;
    try {
      if (!editorLoad.current) {
        editorLoad.current = import('../../legacy').then((module) => {
          editorModule.current = module;
          return module;
        });
      }
      const module = editorModule.current || await editorLoad.current;
      if (!mounted.current || request !== editorRequest.current) return;
      if (!editor.current) editor.current = module.initLegacy();
      editor.current.openRunForEditing(runId, candidateId, intent);
    } catch (e) {
      console.warn('Clip editor init:', e);
      editorLoad.current = null;
    }
  }

  const methods = useMemo(
    () => [...new Set(shownRuns.map((run) => run.reranker))], [shownRuns]);

  const view = useMemo(() => arrangeHistory(shownRuns, {
    platform, method, favoritesOnly, goneRuns, goneClips, keepClips,
  }), [shownRuns, platform, method, favoritesOnly, goneRuns, goneClips, keepClips]);

  const favorites = countFavorites(shownRuns, goneRuns, goneClips);
  const liveRuns = runs.filter((run) => !goneRuns.has(run.runId));
  // Всего в истории — по серверу (показаны свежие и закреплённые), без удаляемых.
  const totalLive = Math.max(liveRuns.length, (total ?? runs.length) - (runs.length - liveRuns.length));
  // Идущий прогон — уже не пустота: «нарежьте первую запись» рядом с ним
  // была бы неправдой.
  const empty = emptyKind({ runs: runs.length, live: liveRuns.length + (active ? 1 : 0),
                            shown: view.runs,
                            favoritesOnly, favorites, emptied: actions.emptied });
  const nomatch = !empty && liveRuns.length > 0 && view.runs === 0;

  function setFavoritesFilter(on) {
    setFavoritesOnly(on);
    setKeepClips(new Set());
    setFavClosed(new Set());
  }

  function onFavorite(run, clip) {
    if (favoritesOnly && clip.favorite) {
      setKeepClips((prev) => new Set(prev).add(clipRef(run.runId, clip.key)));
    }
    actions.toggleFavorite(run, clip);
  }

  function onPin(run) {
    // Нарезка переезжает в другой блок, и нажатая кнопка пересоздаётся там:
    // фокус — на новую, когда переезд случился.
    actions.togglePin(run, () => focusNow(`[data-run-id="${run.runId}"] .hbtn--pin`));
  }

  function onDeleteRun(run, title, button) {
    focusNeighbour(button, '[data-run-id]');
    actions.deleteRun(run, title, () => focusLater(`[data-run-id="${run.runId}"] .hbtn--pin`));
  }

  function onDeleteClip(run, clip, button) {
    const toggle = button.closest('.prof__run')?.querySelector('.prof__cliptoggle');
    focusNeighbour(button, `[data-run-id="${run.runId}"] [data-clip-ref]`, toggle);
    const ref = clipRef(run.runId, clip.key);
    actions.deleteClip(run, clip, () => focusLater(`[data-clip-ref="${ref}"] .hbtn--star`));
  }

  /* Что именно удалит очистка — словами и числами, для окна подтверждения. */
  const facts = useMemo(() => {
    const runsText = countText(t, lang, totalLive, 'prof_n_runs', RUN_FORMS);
    const allLoaded = totalLive <= liveRuns.length;
    const clipCount = liveRuns.reduce((sum, run) => sum + run.clips
      .filter((clip) => !goneClips.has(clipRef(run.runId, clip.key))).length, 0);
    const lede = allLoaded
      ? t('prof_clear_lede',
        'Удалятся все нарезки из истории — {runs} и {clips} — вместе с видеофайлами, субтитрами, превью и версиями правок.')
        .replace('{runs}', runsText)
        .replace('{clips}', countText(t, lang, clipCount, 'prof_n_clips', CLIP_FORMS))
      : t('prof_clear_lede_all',
        'Удалятся все нарезки из истории — {runs} — со всеми клипами, видеофайлами, субтитрами, превью и версиями правок.')
        .replace('{runs}', runsText);
    const list = [];
    if (storage && storage.outputBytes > 0) {
      list.push(t('prof_clear_space', 'Освободится {size} в хранилище.')
        .replace('{size}', humanBytes(storage.outputBytes, lang)));
    }
    const pinned = liveRuns.filter((run) => run.pinned).length;
    const parts = [];
    if (pinned) parts.push(t('prof_clear_part_pinned', 'закреплённых нарезок — {n}').replace('{n}', pinned));
    if (favorites) parts.push(t('prof_clear_part_favs', 'клипов в избранном — {n}').replace('{n}', favorites));
    if (parts.length) {
      // Без согласования с числом («1 … удалит и их»): отметки — перечнем.
      list.push(t('prof_clear_marked', 'Отметки от очистки не защищают: {parts}.')
        .replace('{parts}', parts.join(', ')));
    }
    return { lede, list, confirm: t('prof_clear_confirm', 'Удалить всё') };
  }, [t, lang, totalLive, liveRuns, goneClips, storage, favorites]);

  async function confirmClear() {
    const result = await actions.clearAll(runs.map((run) => run.runId));
    setClearOpen(false);
    setFavoritesFilter(false);
    actions.toast(t('prof_cleared', 'История очищена. Удалено нарезок: {n}.')
      .replace('{n}', result.deleted));
    if (result.skipped) {
      actions.toast(t('prof_cleared_skipped',
        'Не удалено нарезок: {n} — по ним ещё режутся или перерисовываются клипы. Удалите их, когда работа над ними закончится.')
        .replace('{n}', result.skipped), { error: true });
    }
  }

  /* Обработчики карточек — постоянные функции, которые зовут свежие версии.
     Иначе каждая перерисовка вкладки (окно очистки, раскрытие клипов, звезда)
     давала бы карточкам новые функции, memo в HistoryRun не срабатывал бы, и
     ради одной нарезки React заново строил бы все — на длинной истории это
     сотни миллисекунд в первом кадре любой анимации. */
  const latest = useRef(null);
  useLayoutEffect(() => {
    latest.current = {
      onPin, onDeleteRun, onDeleteClip, onFavorite,
      onRated: actions.rememberRating,
      onStop: async (run) => {
        if (!onStopRun) return;
        if (!await onStopRun(run)) {
          actions.toast(t('js_cancel_retry',
            'Не удалось остановить. Проверьте статус и попробуйте ещё раз.'), { error: true });
        }
      },
      onEdit: (target, clip, intent) => openEditor(target.runId, clip.candidateId, intent),
    };
  });
  const card = useMemo(() => ({
    onPin: (...args) => latest.current.onPin(...args),
    onDelete: (...args) => latest.current.onDeleteRun(...args),
    onDeleteClip: (...args) => latest.current.onDeleteClip(...args),
    onFavorite: (...args) => latest.current.onFavorite(...args),
    onRated: (...args) => latest.current.onRated(...args),
    onEdit: (...args) => latest.current.onEdit(...args),
    onStop: (...args) => latest.current.onStop(...args),
  }), []);

  function renderRun(run) {
    return (
      <div key={run.runId}>
        <HistoryRun
          run={routedRuns.find((item) => item.runId === run.runId) || run}
          open={favoritesOnly ? !favClosed.has(run.runId) : openRuns.has(run.runId)}
          goneClips={goneClips}
          t={t}
          lang={lang}
          onToggle={toggleRun}
          onPin={card.onPin}
          onDelete={card.onDelete}
          onEdit={card.onEdit}
          onFavorite={card.onFavorite}
          onRated={card.onRated}
          onDeleteClip={card.onDeleteClip}
          onStop={card.onStop}
        />
        <PilotFeedback runId={run.runId} initialFeedback={run.feedback} t={t} />
      </div>
    );
  }

  // Окно правки стоит в разметке всегда и на одном месте — сразу после
  // списка. initLegacy ищет #clipStage один раз при монтировании, а история
  // сначала приходит пустой: если бы окно стояло в двух ветках по-разному,
  // React пересоздал бы его, и обработчики остались бы на старом узле.
  return (
    <>
      <div className="prof__hist">
        {serverRuns.length ? (
          <Fold gone={!liveRuns.length}>
            <div className="prof__filters">
              <div className="prof__filter" role="group" aria-label={t('prof_filter_platform', 'Платформа')}>
                {[ALL, 'twitch', 'kick', 'youtube'].map((value) => (
                  <button
                    key={value}
                    type="button"
                    className={'prof__chip' + (platform === value ? ' is-on' : '')}
                    aria-pressed={platform === value}
                    onClick={() => setPlatform(value)}
                  >
                    {value === ALL ? t('prof_filter_any', 'Все') :
                      ({ twitch: 'Twitch', kick: 'Kick', youtube: 'YouTube' }[value])}
                  </button>
                ))}
              </div>

              <div className="prof__filter" role="group" aria-label={t('prof_filter_method', 'Метод отбора')}>
                {[ALL, ...methods].map((value) => (
                  <button
                    key={value}
                    type="button"
                    className={'prof__chip' + (method === value ? ' is-on' : '')}
                    aria-pressed={method === value}
                    onClick={() => setMethod(value)}
                  >
                    {value === ALL ? t('prof_filter_any_method', 'Любой метод') : methodLabel(value, lang)}
                  </button>
                ))}
              </div>

              {/* Избранное — отдельным переключателем: это не ещё один
                  способ сортировки, а «показать только отмеченное». */}
              <button
                type="button"
                className={'prof__chip prof__chip--fav' + (favoritesOnly ? ' is-on' : '')}
                aria-pressed={favoritesOnly}
                title={t('prof_filter_fav_hint', 'Только клипы, отмеченные звездой')}
                onClick={() => setFavoritesFilter(!favoritesOnly)}
              >
                <StarIcon size={14} filled={favoritesOnly || favorites > 0} />
                {t('prof_filter_fav', 'Избранное')}
                <span className="prof__chipcount">{favorites}</span>
              </button>

              <p className="prof__count" aria-live="polite">
                {clipCountLabel(view.clips, t, lang)}
              </p>
            </div>
          </Fold>
        ) : null}

        {empty ? (
          <HistoryEmpty kind={empty} t={t} onShowAll={() => setFavoritesFilter(false)} />
        ) : null}

        {nomatch ? (
          <p className="prof__nomatch">
            {t('prof_hist_nomatch', 'Под эти условия ничего не подошло. Снимите один из фильтров.')}
          </p>
        ) : null}

        {view.pinned.length ? (
          <Fold gone={view.pinnedGone}>
            <section className="prof__day prof__day--pinned"
                     aria-label={t('prof_pinned', 'Закреплено')}>
              <h3 className="prof__dayhead">
                <PinIcon size={16} filled className="prof__dayicon" />
                <span>{t('prof_pinned', 'Закреплено')}</span>
                <span className="prof__daymeta">
                  {countText(t, lang, view.pinned.filter((run) => !run.gone).length,
                    'prof_n_runs', RUN_FORMS)}
                  {' · '}{t('prof_pinned_hint', 'держатся наверху, пока не открепите')}
                </span>
              </h3>
              {view.pinned.map(renderRun)}
            </section>
          </Fold>
        ) : null}

        {view.days.map((day) => (
          <Fold key={day.key} gone={day.gone}>
            <section className="prof__day">
              <h3 className="prof__dayhead">
                <span>{dayLabel(day.iso, undefined, lang)}</span>
                <span className="prof__daymeta">
                  {day.runs.filter((run) => !run.gone).length} {t('prof_count_runs', 'прогонов')}
                </span>
              </h3>
              {day.runs.map(renderRun)}
            </section>
          </Fold>
        ))}

        {/* Очистка — в самом низу и тихо: до неё нужно пролистать всю
            историю, и рядом нет ни одного частого действия. В «Избранном»
            её нет: там видна только часть истории, а удалит она всё. */}
        {serverRuns.length ? (
          <Fold gone={!liveRuns.length || favoritesOnly}>
            <footer className="prof__histfoot">
              <p className="prof__histtotal">
                {t('prof_hist_total', 'Всего в истории')}:{' '}
                {countText(t, lang, totalLive, 'prof_n_runs', RUN_FORMS)}
              </p>
              <button type="button" className="prof__clearbtn" onClick={() => setClearOpen(true)}
                      aria-haspopup="dialog">
                <TrashIcon size={14} />
                {t('prof_clear_open', 'Очистить историю…')}
              </button>
            </footer>
          </Fold>
        ) : null}
      </div>
      <ClipStage />
      <ClearHistoryDialog
        open={clearOpen}
        facts={facts}
        t={t}
        onCancel={() => setClearOpen(false)}
        onConfirm={confirmClear}
      />
      <HistoryToasts toasts={actions.toasts} t={t} />
    </>
  );
}
