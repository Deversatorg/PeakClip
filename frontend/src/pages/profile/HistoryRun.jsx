import { memo, useState } from 'react';
import { duration, hms, methodLabel, statusLabel, timeLabel, verticalLabel } from './format';
import { forceDownload } from '../../download';
import Fold from './Fold';
import { clipRef, countText } from './historyView.js';
import { PinIcon, StarIcon, TrashIcon } from './HistoryIcons';

/* Нарезка в истории и её клипы.

   Главное решение вкладки: клип показан не карточкой с превью, а полосой, на
   которой видно ЕГО МЕСТО В ЗАПИСИ. Превью отвечает на «что это», а отрезок на
   линии — на «откуда это взято»: момент на пятом часу эфира и момент на второй
   минуте различаются по смыслу, и в сетке одинаковых карточек эта разница
   исчезает.

   Мета набрана моно и повторяет слова формы запуска, чтобы «Умный отбор» в
   истории и «Умный отбор» в форме читались как одно и то же.

   Действия (план 2026-10-05) у нарезки и у клипа собраны одинаково: одна
   панель справа внизу — отметка с подписью (булавка или звезда) и удаление
   отдельным сегментом за чертой. Всё управление в одном месте и одного вида;
   слева остаётся основное — раскрыть клипы, скачать, править. Удаление
   стоит последним и краснеет только при наведении: промахнуться в него
   трудно, а «Отменить» даёт ещё пять секунд. */

/* Значок площадки на ярлыке источника — фирменный силуэт в фирменном цвете,
   чтобы запись узнавалась с одного взгляда. Подпись рядом остаётся: значок
   для узнавания, слово — для того, кто значка не знает. */
function SourceMark({ platform }) {
  if (platform === 'twitch') {
    return (
      <svg className="prof__srcmark" width="13" height="14" viewBox="0 0 20 22" aria-hidden="true">
        <path d="M2.5 1L1 5v14h5v3h3l3-3h4l5-5V1z" fill="#9146ff" />
        <path d="M5 3h14v10l-3 3h-5l-3 3v-3H5z" fill="var(--src-hole, #0c0c10)" />
        <rect x="10" y="6" width="2" height="5" fill="#9146ff" />
        <rect x="14.5" y="6" width="2" height="5" fill="#9146ff" />
      </svg>
    );
  }
  return (
    <svg className="prof__srcmark" width="16" height="12" viewBox="0 0 24 17" aria-hidden="true">
      <rect width="24" height="17" rx="4.5" fill="#ff0000" />
      <path d="M9.5 4.5l6.5 4-6.5 4z" fill="#fff" />
    </svg>
  );
}

/* Итог прогона — кольцо завершения: кольцо заполнено настолько, насколько
   удался прогон. Готово — полное салатовое кольцо с галочкой (при появлении
   кольцо один раз дорисовывается, потом вычерчивается галочка); без
   переранжирования — полное жёлтое; часть клипов — жёлтая дуга и число
   вышедших клипов внутри; ничего не нашлось и сбой — красное пунктирное
   кольцо, перечёркнутое или с «!»; отменён — серое кольцо и «стоп». Всё
   рисуется currentColor, цвет задаёт CSS (.prof__status--*). Слово — в
   подсказке и для экранного диктора. */
const RING = 2 * Math.PI * 11;   // длина окружности r=11

function StatusMark({ status, clips = 0 }) {
  const stroke = { fill: 'none', stroke: 'currentColor', strokeLinecap: 'round', strokeLinejoin: 'round' };
  const check = <path className="prof__ring-check" d="M9 14.4l3.3 3.3 6.7-7.2" {...stroke} strokeWidth="2.4" />;
  let ring;
  let mark;
  if (status === 'partial') {
    ring = (
      <>
        <circle cx="14" cy="14" r="11" className="prof__ring-track" fill="none" strokeWidth="2.5" />
        <circle cx="14" cy="14" r="11" {...stroke} strokeWidth="2.5"
                strokeDasharray={`${RING * 0.6} ${RING}`} transform="rotate(-90 14 14)" />
      </>
    );
    mark = (
      <text x="14" y="17.4" textAnchor="middle" className="prof__ring-num">{clips}</text>
    );
  } else if (status === 'error' || status === 'empty') {
    ring = <circle cx="14" cy="14" r="11" {...stroke} strokeWidth="2.2" strokeDasharray="5 3.6" />;
    mark = status === 'error'
      ? <><path d="M14 8.6v6.4" {...stroke} strokeWidth="2.4" /><circle cx="14" cy="19" r="1.3" fill="currentColor" /></>
      : <path d="M10.5 17.5l7-7" {...stroke} strokeWidth="2.4" />;
  } else if (status === 'cancelled') {
    ring = <circle cx="14" cy="14" r="11" {...stroke} strokeWidth="2.5" />;
    mark = <rect x="10.5" y="10.5" width="7" height="7" rx="1.2" fill="currentColor" />;
  } else {   // ok и degraded — клипы готовы
    ring = (
      <circle cx="14" cy="14" r="11" className="prof__ring-full" {...stroke} strokeWidth="2.5"
              fillOpacity=".1" style={{ fill: 'currentColor' }} transform="rotate(-90 14 14)" />
    );
    mark = check;
  }
  return (
    <svg className="prof__ring" width="28" height="28" viewBox="0 0 28 28" aria-hidden="true">
      {ring}
      {mark}
    </svg>
  );
}

function getRunDisplayTitle(run) {
  if (run.title && !run.title.startsWith('http://') && !run.title.startsWith('https://')) {
    return run.title;
  }
  // Попытка извлечь название стрима/видео из заголовков клипов (в режиме «подряд»: «Часть 1. Название»)
  if (run.clips && run.clips.length) {
    for (const clip of run.clips) {
      if (clip.title) {
        const match = clip.title.match(/^Часть\s+\d+[.:\s-]+(.+)$/i);
        if (match && match[1].trim()) {
          return match[1].trim();
        }
      }
    }
  }
  return run.title || (run.platform === 'twitch' ? 'Twitch' : 'YouTube');
}

/* Микроанимация нажатия — только от нажатия. Повесь её на состояние
   (aria-pressed), и каждая отмеченная звезда вспыхивала бы при загрузке
   страницы и раскрытии нарезки. Поэтому кнопка получает data-anim в момент
   щелчка, а CSS играет по нему; перезапуск — через сброс и перерасчёт. */
const reducedMotion = () => typeof window !== 'undefined' && !!window.matchMedia
  && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function replay(node, name) {
  if (!node) return;
  node.removeAttribute('data-anim');
  void node.offsetWidth;   // eslint-disable-line no-void -- перезапуск CSS-анимации
  node.setAttribute('data-anim', name);
}

function ClipLine({ run, clip, index, gone, t, onEdit, onFavorite, onDelete }) {
  const mainUrl = clip.mainUrl || clip.verticalUrl || clip.url;
  const dlUrl = clip.downloadUrl || mainUrl;
  const hasVertical = !!clip.verticalUrl;
  const hasHorizontal = !!clip.url;
  const isVerticalPrimary = hasVertical && clip.vertical && clip.vertical !== 'off';
  const title = clip.title || t('prof_clip_untitled', 'Клип без названия');

  return (
    <Fold as="li" gone={gone} data-clip-ref={clipRef(run.runId, clip.key)}
          style={{ '--i': index }}>
      <div className={'clipline' + (clip.favorite ? ' is-fav' : '')}>
        {/* Превью — ссылка на главный вариант клипа (9:16 если заказывался). */}
        {mainUrl ? (
          <a href={mainUrl} target="_blank" rel="noopener noreferrer"
             className="clipline__thumblink"
             aria-label={t('prof_clip_open', 'Открыть клип')}>
            {clip.thumb ? (
              <img className="clipline__thumb" src={clip.thumb} alt=""
                   width="112" height="63" loading="lazy" />
            ) : <span className="clipline__thumb" aria-hidden="true" />}
          </a>
        ) : <span className="clipline__thumb" aria-hidden="true" />}

        <div className="clipline__body">
          <p className="clipline__title">{clip.title}</p>

          {/* Отрезок на линии всей записи: где именно в эфире нашёлся момент. */}
          <div
            className="clipline__span"
            role="img"
            aria-label={`${t('prof_clip_at', 'Момент на')} ${hms(clip.atSec)} ${t('prof_clip_of', 'из')} ${hms(run.vodDurationSec)}`}
          >
            <span
              className="clipline__mark"
              style={{
                left: `${(clip.atSec / run.vodDurationSec) * 100}%`,
                width: `${Math.max(1.5, (clip.durationSec / run.vodDurationSec) * 100)}%`,
              }}
            />
          </div>

          {/* Мета: таймкод, длительность и параметры рендера. */}
          <p className="clipline__meta">
            {hms(clip.atSec)} · {duration(clip.durationSec)}
          </p>
          <p className="clipline__meta clipline__meta--dim">
            {verticalLabel(clip.vertical)} · {clip.resolution} ·{' '}
            {clip.burnSubs
              ? t('prof_clip_subs_on', 'субтитры в кадре')
              : t('prof_clip_subs_off', 'субтитры файлом')}
          </p>

          <div className="clipline__actions">
            {dlUrl ? (
              <button
                type="button"
                className="btn btn--sm clipline__dlbtn"
                onClick={(e) => {
                  e.preventDefault();
                  forceDownload(dlUrl, `${clip.title || 'clip'}.mp4`);
                }}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" style={{ marginRight: '6px', verticalAlign: '-1px' }}>
                  <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                  <polyline points="7 10 12 15 17 10" />
                  <line x1="12" y1="15" x2="12" y2="3" />
                </svg>
                {t('prof_clip_download', 'Скачать')} {isVerticalPrimary ? '9:16' : '16:9'}
              </button>
            ) : null}
            {/* Правка — в том же окне, что сразу после нарезки, и
                прямо здесь: открывает прогон с этим клипом в окне
                (openRunForEditing в legacy.js). Пока файлов нет
                (срок хранения вышел), править нечего. */}
            {mainUrl ? (
              <button
                type="button"
                className="clipline__editbtn"
                onClick={() => onEdit(clip)}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M12 20h9" />
                  <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z" />
                </svg>
                {t('prof_clip_edit', 'Редактировать')}
              </button>
            ) : null}
            {hasVertical && hasHorizontal ? (
              <a
                href={isVerticalPrimary ? clip.url : clip.verticalUrl}
                className="clipline__altlink"
                target="_blank"
                rel="noopener noreferrer"
                title={isVerticalPrimary ? t('prof_clip_open_wide', 'Открыть версию 16:9') : t('prof_clip_open_vert', 'Открыть версию 9:16')}
              >
                {isVerticalPrimary ? '16:9' : '9:16'}
              </a>
            ) : null}
            {/* Управление клипом — одной панелью в конце строки, как у
                нарезки: звезда с подписью и удаление отдельным сегментом за
                чертой. Работа с файлом — слева, решения о клипе — справа. */}
            <div className="hbar" role="group" aria-label={t('prof_clip_actions', 'Действия с клипом')}>
              <button
                type="button"
                className="hbtn hbtn--star"
                aria-pressed={!!clip.favorite}
                aria-label={(clip.favorite
                  ? t('prof_faved_label', 'В избранном')
                  : t('prof_fav_label', 'В избранное')) + ': ' + title}
                title={clip.favorite
                  ? t('prof_fav_off', 'Убрать из избранного')
                  : t('prof_fav_on_hint', 'В избранное — клип найдётся фильтром «Избранное»')}
                onClick={(event) => {
                  replay(event.currentTarget, clip.favorite ? 'off' : 'on');
                  onFavorite(clip);
                }}
                onAnimationEnd={(event) => {
                  if (event.target.classList.contains('hicon')) event.currentTarget.removeAttribute('data-anim');
                }}
              >
                <span className="hbtn__ico">
                  <StarIcon size={16} filled={!!clip.favorite} />
                  <span className="hbtn__burst" aria-hidden="true" />
                </span>
                <span className="hbtn__label">
                  {clip.favorite ? t('prof_faved_label', 'В избранном') : t('prof_fav_label', 'В избранное')}
                </span>
              </button>
              <button
                type="button"
                className="hbtn hbtn--danger"
                aria-label={t('prof_clip_delete', 'Удалить клип') + ': ' + title}
                title={t('prof_clip_delete_hint', 'Удалить клип вместе с файлами. 5 секунд можно отменить')}
                onClick={(event) => onDelete(clip, event.currentTarget)}
              >
                <TrashIcon />
              </button>
            </div>
          </div>
        </div>
      </div>
    </Fold>
  );
}

const CLIP_FORMS = { one: '{n} клип', few: '{n} клипа', many: '{n} клипов', other: '{n} клипа' };

// Сколько кадров на плёнке свёрнутой нарезки; остальное — плиткой «+N».
const STRIP = 4;

function HistoryRun({
  run, open, goneClips, t, lang, onToggle, onPin, onDelete, onEdit, onFavorite, onDeleteClip,
}) {
  const displayTitle = getRunDisplayTitle(run);
  const sourceUrl = run.sourceUrl || (run.title && run.title.startsWith('http') ? run.title : null);
  const live = run.clips.filter((clip) => !goneClips.has(clipRef(run.runId, clip.key)));
  const favorites = live.filter((clip) => clip.favorite).length;
  const panelId = 'prof-clips-' + run.runId;

  /* Клипы свёрнутой нарезки в разметке не держатся. Раньше каждая из
     десятков нарезок носила в себе свёрнутый список — тысячи узлов, которых
     никто не видит, — и любое изменение стилей страницы (модальное окно
     делает её инертной, тема, язык) пересчитывало их все: открытие окна
     очистки стоило сотни миллисекунд. Список появляется при раскрытии и
     остаётся, пока доигрывает сворачивание (closing), — иначе высота
     схлопнулась бы рывком. Состояние — по образцу React «поправить
     состояние при смене свойства» (без эффекта и лишнего кадра). */
  const [prevOpen, setPrevOpen] = useState(open);
  const [closing, setClosing] = useState(false);
  if (prevOpen !== open) {
    setPrevOpen(open);
    setClosing(!open && !reducedMotion());
  }
  const listShown = open || closing;
  const hasClips = run.clips.length > 0;

  /* Вся верхняя часть карточки раскрывает клипы: попасть в маленькую кнопку
     больше не нужно. Ссылки и кнопки внутри живут своей жизнью, а
     выделенный мышью текст (скопировать название) карточку не дёргает.
     Клавиатуре и экранному диктору — настоящая кнопка ниже, с
     aria-expanded: щелчок по карточке лишь дублирует её. */
  function onSummaryClick(event) {
    if (!hasClips) return;
    if (event.target.closest('a, button, input, textarea, select, label')) return;
    const selection = window.getSelection ? window.getSelection() : null;
    if (selection && !selection.isCollapsed && String(selection).trim()) return;
    onToggle(run.runId);
  }

  return (
    <Fold gone={run.gone} data-run-id={run.runId}>
      {/* Имя для View Transitions ставится только на время переезда
          (useHistoryActions.animateLayout): постоянное имя на каждой
          карточке заставляло браузер снимать их все. */}
      <article className={'prof__run' + (run.pinned ? ' is-pinned' : '') + (open ? ' is-open' : '')}>
        <div className={'prof__runsum' + (hasClips ? '' : ' is-static')} onClick={onSummaryClick}>
        <header className="prof__runhead">
          <span className={'prof__src prof__src--' + run.platform}>
            <SourceMark platform={run.platform} />
            {run.platform === 'twitch' ? 'Twitch' : 'YouTube'}
          </span>
          <h4 className="prof__runtitle">
            {sourceUrl ? (
              <a
                href={sourceUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="prof__runlink"
                title={displayTitle}
              >
                {displayTitle}
              </a>
            ) : (
              displayTitle
            )}
          </h4>
          {/* Кольцо — только итог прогона. Действий рядом нет: булавка у
              кольца читалась как часть статуса. */}
          <span className={'prof__status prof__status--' + run.status}
                role="img" aria-label={statusLabel(run.status)} title={statusLabel(run.status)}>
            <StatusMark status={run.status} clips={(run.clips || []).length} />
          </span>
        </header>

        <p className="prof__runmeta">
          {timeLabel(run.startedAt)} · {methodLabel(run.reranker)} ·{' '}
          {t('prof_run_len', 'запись')} {hms(run.vodDurationSec)} ·{' '}
          {t('prof_run_spent', 'нарезка')} {duration(run.elapsedSec)}
          {/* Когда клипы исчезнут. Узнавать об этом постфактум — это потеря
              данных глазами человека, который их ждал. */}
          {run.expiresAt ? (<>{' · '}{t('prof_run_expires', 'хранится до')}{' '}
            {new Date(run.expiresAt).toLocaleDateString()}</>) : null}
        </p>

        {/* Плёнка — что внутри, ещё до раскрытия: кадры первых клипов на
            ленте с перфорацией, остальные — плиткой «+N». Где каждый момент
            в записи, показывает строка клипа после раскрытия. */}
        {hasClips ? (
          <div className="prof__strip" aria-hidden="true">
            {live.slice(0, STRIP).map((clip, i) => (clip.thumb
              ? <img key={clip.key || i} className="prof__frame" src={clip.thumb} alt=""
                     width="64" height="36" loading="lazy" />
              : <span key={clip.key || i} className="prof__frame prof__frame--blank">{i + 1}</span>))}
            {live.length > STRIP ? (
              <span className="prof__frame prof__frame--more">+{live.length - STRIP}</span>
            ) : null}
          </div>
        ) : null}

        <div className="prof__runfoot">
          {hasClips ? (
            <button type="button" className="prof__cliptoggle"
                    aria-expanded={open}
                    aria-controls={panelId}
                    onClick={() => onToggle(run.runId)}>
              <span className="prof__cliptoggle-chev" aria-hidden="true">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                     strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M6 9l6 6 6-6" />
                </svg>
              </span>
              <span className="prof__cliptoggle-text">
                {open
                  ? t('prof_clips_hide', 'Скрыть клипы')
                  : t('prof_clips_show_n', 'Показать {clips}')
                    .replace('{clips}', countText(t, lang, live.length, 'prof_n_clips', CLIP_FORMS))}
              </span>
              {/* Звёзды внутри видны и у свёрнутой нарезки. */}
              {favorites ? (
                <span className="prof__cliptoggle-fav"
                      title={t('prof_fav_inside', 'Клипов в избранном')}>
                  <StarIcon size={12} filled />{favorites}
                </span>
              ) : null}
            </button>
          ) : null}
          {/* Управление нарезкой — одной панелью справа: булавка с подписью
              (состояние видно словом, а не только заливкой значка) и удаление
              отдельным сегментом за чертой — рядом, но не впритык. */}
          <div className="hbar" role="group" aria-label={t('prof_run_actions', 'Действия с нарезкой')}>
            <button
              type="button"
              className="hbtn hbtn--pin"
              aria-pressed={!!run.pinned}
              aria-label={(run.pinned
                ? t('prof_pinned_label', 'Закреплено')
                : t('prof_pin_label', 'Закрепить')) + ': ' + displayTitle}
              title={run.pinned
                ? t('prof_pin_off_hint', 'Открепить — нарезка вернётся на место по дате')
                : t('prof_pin_on', 'Закрепить наверху списка')}
              onClick={(event) => {
                replay(event.currentTarget, run.pinned ? 'off' : 'on');
                onPin(run);
              }}
            >
              <span className="hbtn__ico"><PinIcon size={16} filled={!!run.pinned} /></span>
              <span className="hbtn__label">
                {run.pinned ? t('prof_pinned_label', 'Закреплено') : t('prof_pin_label', 'Закрепить')}
              </span>
            </button>
            <button
              type="button"
              className="hbtn hbtn--danger"
              aria-label={t('prof_run_delete', 'Удалить нарезку') + ': ' + displayTitle}
              title={t('prof_run_delete_hint', 'Удалить нарезку со всеми клипами и файлами. 5 секунд можно отменить')}
              onClick={(event) => onDelete(run, displayTitle, event.currentTarget)}
            >
              <TrashIcon />
            </button>
          </div>
        </div>
        </div>

        <div className="prof__clipwrap" id={panelId}
             data-open={open ? 'true' : 'false'}
             inert={!open}
             onTransitionEnd={(event) => {
               if (event.target === event.currentTarget && !open) setClosing(false);
             }}>
          <div className="prof__clipinner">
            <ul className="cliplist">
              {listShown ? run.clips.map((clip, index) => (
                <ClipLine
                  key={clip.key || clip.candidateId}
                  run={run}
                  clip={clip}
                  index={index}
                  gone={goneClips.has(clipRef(run.runId, clip.key))}
                  t={t}
                  onEdit={(target) => onEdit(run, target)}
                  onFavorite={(target) => onFavorite(run, target)}
                  onDelete={(target, button) => onDeleteClip(run, target, button)}
                />
              )) : null}
            </ul>
          </div>
        </div>
      </article>
    </Fold>
  );
}

/* Карточка перерисовывается, только если изменилось то, что она показывает.
   Раскладка истории (historyView) и отметки страницы создают новые объекты
   нарезок при каждом пересчёте, хотя у большинства ничего не поменялось;
   сравнение по полям и по самим клипам (их объекты переиспользуются)
   отсекает такие пустые перерисовки. */
const RUN_FIELDS = ['runId', 'title', 'sourceUrl', 'platform', 'status', 'reranker', 'startedAt',
  'vodDurationSec', 'elapsedSec', 'expiresAt', 'pinned', 'pinnedAt', 'gone', 'liveClips'];

function sameCard(prev, next) {
  if (prev.open !== next.open || prev.t !== next.t || prev.lang !== next.lang
      || prev.onToggle !== next.onToggle
      || prev.onPin !== next.onPin || prev.onDelete !== next.onDelete || prev.onEdit !== next.onEdit
      || prev.onFavorite !== next.onFavorite || prev.onDeleteClip !== next.onDeleteClip) return false;
  const a = prev.run;
  const b = next.run;
  if (a !== b) {
    if (RUN_FIELDS.some((field) => a[field] !== b[field])) return false;
    if (a.clips.length !== b.clips.length || a.clips.some((clip, i) => clip !== b.clips[i])) return false;
  }
  if (prev.goneClips !== next.goneClips) {
    return b.clips.every((clip) => prev.goneClips.has(clipRef(b.runId, clip.key))
      === next.goneClips.has(clipRef(b.runId, clip.key)));
  }
  return true;
}

export default memo(HistoryRun, sameCard);
