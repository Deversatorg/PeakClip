import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  dayLabel, duration, groupByDay, hms, methodLabel, statusLabel, timeLabel, verticalLabel,
} from './format';

/* История клипов.

   Главное решение вкладки: клип показан не карточкой с превью, а полосой, на
   которой видно ЕГО МЕСТО В ЗАПИСИ. Превью отвечает на «что это», а отрезок на
   линии — на «откуда это взято»: момент на пятом часу эфира и момент на второй
   минуте различаются по смыслу, и в сетке одинаковых карточек эта разница
   исчезает.

   Мета набрана моно и повторяет слова формы запуска, чтобы «Умный отбор» в
   истории и «Умный отбор» в форме читались как одно и то же. */

const ALL = 'all';

export default function ClipHistoryTab({ runs, t }) {
  const [platform, setPlatform] = useState(ALL);
  const [method, setMethod] = useState(ALL);

  const methods = useMemo(
    () => [...new Set(runs.map((run) => run.reranker))], [runs]);

  const filtered = useMemo(() => runs.filter(
    (run) => (platform === ALL || run.platform === platform)
      && (method === ALL || run.reranker === method),
  ), [runs, platform, method]);

  const days = useMemo(() => groupByDay(filtered), [filtered]);
  const clipCount = filtered.reduce((sum, run) => sum + run.clips.length, 0);

  if (!runs.length) {
    return (
      <div className="prof__empty gcard sketchy">
        <h3>{t('prof_hist_empty_title', 'Здесь появятся ваши клипы')}</h3>
        <p>
          {t('prof_hist_empty_text',
            'Каждый прогон остаётся в истории: откуда взят момент, каким методом выбран и что получилось на выходе.')}
        </p>
        <Link className="btn" to="/#run">{t('prof_hist_empty_cta', 'Нарезать первую запись')}</Link>
      </div>
    );
  }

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
          {clipCount} {t('prof_count_clips', 'клипов')}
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
              {day.runs.length} {t('prof_count_runs', 'прогонов')}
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
                {run.clips.map((clip) => (
                  <li className="clipline" key={clip.candidateId}>
                    {/* Превью — ссылка на сам клип. Без неё история показывала
                        бы, что клип был, но не давала бы его открыть. Нет
                        превью (или срок хранения истёк) — пустая плашка того же
                        размера, а не сломанная картинка. */}
                    {clip.url ? (
                      <a href={clip.url} target="_blank" rel="noopener noreferrer"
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

                      {/* Отрезок на линии всей записи: где именно в эфире нашёлся
                          момент. Минимальная ширина 1.5% — иначе сорокасекундный
                          клип на шестичасовой записи превратился бы в невидимую
                          точку. */}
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

                      {/* Мета в две строки, а не в одну из пяти пунктов: первая
                          отвечает «где и сколько», вторая «в каком виде». Одной
                          строкой это читается как поток, в котором не найти
                          нужное. */}
                      <p className="clipline__meta">
                        {hms(clip.atSec)} · {duration(clip.durationSec)}
                      </p>
                      <p className="clipline__meta clipline__meta--dim">
                        {verticalLabel(clip.vertical)} · {clip.resolution} ·{' '}
                        {clip.burnSubs
                          ? t('prof_clip_subs_on', 'субтитры в кадре')
                          : t('prof_clip_subs_off', 'субтитры файлом')}
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            </article>
          ))}
        </section>
      ))}
    </>
  );
}
