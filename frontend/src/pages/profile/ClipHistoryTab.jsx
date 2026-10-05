import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  clipCountLabel, dayLabel, duration, groupByDay, hms, methodLabel, runCountLabel, statusLabel, timeLabel,
  verticalLabel,
} from './format';
import { forceDownload } from '../../download';
import ClipStage from '../../components/ClipStage';
import { initLegacy } from '../../legacy';
import PilotFeedback from './PilotFeedback';

/* История клипов.

   Главное решение вкладки: клип показан не карточкой с превью, а полосой, на
   которой видно ЕГО МЕСТО В ЗАПИСИ. Превью отвечает на «что это», а отрезок на
   линии — на «откуда это взято»: момент на пятом часу эфира и момент на второй
   минуте различаются по смыслу, и в сетке одинаковых карточек эта разница
   исчезает.

   Мета набрана моно и повторяет слова формы запуска, чтобы «Умный отбор» в
   истории и «Умный отбор» в форме читались как одно и то же. */

const ALL = 'all';
const clipRoute = (fileId, action, fallback) => fileId
  ? `/api/clips/${encodeURIComponent(fileId)}/${action}` : fallback;

export default function ClipHistoryTab({ runs, t, lang, onEdited }) {
  const [platform, setPlatform] = useState(ALL);
  const [method, setMethod] = useState(ALL);

  /* Правка клипа — в том же окне, что сразу после нарезки, но здесь, на
     месте: ClipStage стоит на странице всегда, а initLegacy без формы запуска
     поднимает только окно и его обработчики. После закрытия окна история
     перечитывается: новое название и вшитый файл должны быть видны сразу. */
  const editor = useRef(null);
  const editedRef = useRef(onEdited);
  useEffect(() => { editedRef.current = onEdited; }, [onEdited]);
  useEffect(() => {
    try {
      editor.current = initLegacy();
    } catch (e) {
      console.warn('Clip editor init:', e);
    }
    const stage = document.getElementById('clipStage');
    const onClose = () => { if (editedRef.current) editedRef.current(); };
    if (stage) stage.addEventListener('close', onClose);
    return () => { if (stage) stage.removeEventListener('close', onClose); };
  }, []);

  function openEditor(runId, candidateId) {
    if (editor.current) editor.current.openRunForEditing(runId, candidateId);
  }

  const methods = useMemo(
    () => [...new Set(runs.map((run) => run.reranker))], [runs]);

  const filtered = useMemo(() => runs.filter(
    (run) => (platform === ALL || run.platform === platform)
      && (method === ALL || run.reranker === method),
  ), [runs, platform, method]);

  const days = useMemo(() => groupByDay(filtered), [filtered]);
  const clipCount = filtered.reduce((sum, run) => sum + run.clips.length, 0);

  // Окно правки стоит в разметке всегда и на одном месте — последним, после
  // пустого экрана или списка. initLegacy ищет #clipStage один раз при
  // монтировании, а история сначала приходит пустой: если бы окно стояло в
  // двух ветках по-разному, React пересоздал бы его, и обработчики остались
  // бы на старом узле.
  return (
    <>
      {runs.length ? renderList() : (
        <div className="prof__empty gcard sketchy">
          <h3>{t('prof_hist_empty_title', 'Здесь появятся ваши клипы')}</h3>
          <p>
            {t('prof_hist_empty_text',
              'Каждый прогон остаётся в истории: откуда взят момент, каким методом выбран и что получилось на выходе.')}
          </p>
          <Link className="btn" to="/#run">{t('prof_hist_empty_cta', 'Нарезать первую запись')}</Link>
        </div>
      )}
      <ClipStage />
    </>
  );

  function renderList() {
    return (
      <>
        <div className="prof__filters">
          <div className="prof__filter" role="group" aria-label={t('prof_filter_platform', 'Платформа')}>
            {[ALL, 'twitch', 'youtube'].map((value) => (
              <button
                key={value}
                type="button"
                className={'prof__chip' + (platform === value ? ' is-on' : '')}
                aria-pressed={platform === value}
                onClick={() => setPlatform(value)}
              >
                {value === ALL ? t('prof_filter_any', 'Все') : value === 'twitch' ? 'Twitch' : 'YouTube'}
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
                {value === ALL ? t('prof_filter_any_method', 'Любой метод') : methodLabel(value)}
              </button>
            ))}
          </div>

          <p className="prof__count" aria-live="polite">
            {clipCountLabel(clipCount, t, lang)}
          </p>
        </div>

        {!filtered.length ? (
          <p className="prof__nomatch">
            {t('prof_hist_nomatch', 'Под эти условия ничего не подошло. Снимите один из фильтров.')}
          </p>
        ) : null}

        {days.map((day) => (
          <section className="prof__day" key={day.key}>
            <h3 className="prof__dayhead">
              <span>{dayLabel(day.iso)}</span>
              <span className="prof__daymeta">
                {runCountLabel(day.runs.length, t, lang)}
              </span>
            </h3>

            {day.runs.map((run) => (
              <article className="prof__run" key={run.runId}>
                <header className="prof__runhead">
                  <span className={'prof__src prof__src--' + run.platform}>
                    {run.platform === 'twitch' ? 'Twitch' : 'YouTube'}
                  </span>
                  <h4 className="prof__runtitle">{run.title}</h4>
                  <span className={'prof__status prof__status--' + run.status}>
                    {statusLabel(run.status)}
                  </span>
                </header>
                {run.sourceCredit ? (
                  <p className="prof__runcredit">{run.sourceCredit}</p>
                ) : null}

                <p className="prof__runmeta">
                  {timeLabel(run.startedAt)} · {methodLabel(run.reranker)} ·{' '}
                  {t('prof_run_len', 'запись')} {hms(run.vodDurationSec)} ·{' '}
                  {t('prof_run_spent', 'нарезка')} {duration(run.elapsedSec)}
                  {/* Когда клипы исчезнут. Узнавать об этом постфактум — это потеря
                      данных глазами человека, который их ждал. */}
                  {run.expiresAt ? (<>{' · '}{t('prof_run_expires', 'хранится до')}{' '}
                    {new Date(run.expiresAt).toLocaleDateString()}</>) : null}
                </p>

                <ul className="cliplist">
                  {run.clips.map((clip) => {
                    const mainUrl = clip.mainUrl || clip.verticalUrl || clip.url;
                    const dlUrl = clip.downloadUrl || mainUrl;
                    const hasVertical = !!clip.verticalUrl;
                    const hasHorizontal = !!clip.url;
                    const isVerticalPrimary = hasVertical && clip.vertical && clip.vertical !== 'off';
                    const ids = clip.clipIds || {};
                    const mainId = isVerticalPrimary ? ids.vertical : (ids.horizontal || ids.vertical);
                    const alternateId = isVerticalPrimary ? ids.horizontal : ids.vertical;
                    const openUrl = clipRoute(mainId, 'open', mainUrl);
                    const downloadUrl = clipRoute(mainId, 'download', dlUrl);
                    const thumbUrl = clipRoute(ids.thumb, 'open', clip.thumb);

                    return (
                      <li className="clipline" key={clip.candidateId}>
                        {/* Превью — ссылка на главный вариант клипа (9:16 если заказывался). */}
                        {mainUrl ? (
                          <a href={openUrl} target="_blank" rel="noopener noreferrer"
                             className="clipline__thumblink"
                             aria-label={t('prof_clip_open', 'Открыть клип')}>
                            {clip.thumb ? (
                              <img className="clipline__thumb" src={thumbUrl} alt=""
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
                              <a
                                href={downloadUrl}
                                className="btn btn--sm clipline__dlbtn"
                                onClick={mainId ? undefined : (e) => {
                                  e.preventDefault();
                                  e.stopPropagation();
                                  forceDownload(dlUrl, `${clip.title || 'clip'}.mp4`);
                                }}
                              >
                                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" style={{ marginRight: '6px', verticalAlign: '-1px' }}>
                                  <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                                  <polyline points="7 10 12 15 17 10" />
                                  <line x1="12" y1="15" x2="12" y2="3" />
                                </svg>
                                {t('prof_clip_download', 'Скачать')} {isVerticalPrimary ? '9:16' : '16:9'}
                              </a>
                            ) : null}
                            {/* Правка — в том же окне, что сразу после нарезки, и
                                прямо здесь: открывает прогон с этим клипом в окне
                                (openRunForEditing в legacy.js). Пока файлов нет
                                (срок хранения вышел), править нечего. */}
                            {mainUrl ? (
                              <button
                                type="button"
                                className="clipline__editbtn"
                                onClick={() => openEditor(run.runId, clip.candidateId)}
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
                                href={clipRoute(alternateId, 'open',
                                  isVerticalPrimary ? clip.url : clip.verticalUrl)}
                                className="clipline__altlink"
                                target="_blank"
                                rel="noopener noreferrer"
                                title={isVerticalPrimary ? t('prof_clip_open_wide', 'Открыть версию 16:9') : t('prof_clip_open_vert', 'Открыть версию 9:16')}
                              >
                                {isVerticalPrimary ? '16:9' : '9:16'}
                              </a>
                            ) : null}
                          </div>
                        </div>
                      </li>
                    );
                  })}
                </ul>
                <PilotFeedback key={run.runId} runId={run.runId}
                               initialFeedback={run.feedback} t={t} />
              </article>
            ))}
          </section>
        ))}
      </>
    );
  }
}
