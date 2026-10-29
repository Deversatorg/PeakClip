import ClipStage from './ClipStage';

export default function RunTool({ ready = false }) {
  return (
    <>
<section className="section section--line" id="run" aria-labelledby="run-title" inert={!ready} aria-busy={!ready}>
  <div className="shell">
    <div className="section__head reveal">
      <div className="section__num">03</div>
      <div>
        <span className="eyebrow eyebrow--data">Run it</span>
        <h2 className="section__title" id="run-title" data-i18n="run_title">Запустить на своей записи: стрим или видео</h2>
      </div>
    </div>

    <div id="banner" className="banner hidden" role="alert"></div>

    {/* ————— INPUT ————— */}
    <div className="panel" id="form-section">
      <div className="panel__head">
        <span className="panel__title" data-i18n="panel_source">Источник</span>
        <span className="chip" data-i18n="chip_one">один запуск за раз</span>
      </div>

      <div className="studio no-platform" id="studio">

        {/* —— платформа —— */}
        <fieldset className="gcard sketchy" style={{  marginBottom: '24px'}}>
          <legend className="vh" data-i18n="hdr_platform">Платформа</legend>
          <h3 className="gcard__t" aria-hidden="true" data-i18n="hdr_platform">Платформа</h3>
          <div className="opts">
            <label className="opt">
              <input type="radio" name="platform" defaultValue="twitch" className="vh" />
              <span className="opt__box sketchy">
                <span className="opt__name">
                  {/* те же марки, что на рубильнике в первом экране:
                       выбор источника выглядит одинаково по всей странице */}
                  <svg width="22" height="22" viewBox="0 0 20 20" aria-hidden="true"
                       style={{  marginRight: '8px',   verticalAlign: 'middle'}}>
                    <path d="M1 1h18v12l-4 4h-4l-3.5 3.5V17H1z" fill="#d8ff3e"/>
                    <rect x="7.5" y="4.5" width="2" height="6" fill="#08080a"/>
                    <rect x="12" y="4.5" width="2" height="6" fill="#08080a"/>
                  </svg>
                  <span data-i18n="opt_twitch">Twitch</span>
                </span>
                <span className="opt__hint" data-i18n="opt_twitch_desc">Запись стрима · момент по всплеску чата</span>
              </span>
            </label>
            <label className="opt">
              <input type="radio" name="platform" defaultValue="kick" className="vh" />
              <span className="opt__box sketchy">
                <span className="opt__name">
                  <svg width="22" height="22" viewBox="0 0 20 20" aria-hidden="true"
                       style={{ marginRight: '8px', verticalAlign: 'middle' }}>
                    <path d="M2 2h5v6l5-6h6l-7 8 7 8h-6l-5-6v6H2z" fill="#53fc18" />
                  </svg>
                  <span data-i18n="opt_kick">Kick</span>
                </span>
                <span className="opt__hint" data-i18n="opt_kick_desc">Завершённая запись · момент по всплеску чата</span>
              </span>
            </label>
            <label className="opt">
              <input type="radio" name="platform" defaultValue="youtube" className="vh" />
              <span className="opt__box sketchy">
                <span className="opt__name">
                  <svg width="22" height="22" viewBox="0 0 20 20" aria-hidden="true"
                       style={{  marginRight: '8px',   verticalAlign: 'middle'}}>
                    <rect x="0.5" y="3" width="19" height="14" rx="4.5" fill="#ff4d2e"/>
                    <path d="M8 6.5l5.5 3.5L8 13.5z" fill="#08080a"/>
                  </svg>
                  <span data-i18n="opt_youtube">YouTube</span>
                </span>
                <span className="opt__hint" data-i18n="opt_youtube_desc">Любое видео · момент по пикам перемоток</span>
              </span>
            </label>
          </div>
        </fieldset>

        <p className="platform-gate-hint" id="platformGateHint" data-i18n="hint_pick_platform">Выбери платформу выше, чтобы настроить нарезку.</p>

        {/* —— ссылка —— */}
        <div className="urlbox">
          <label htmlFor="url" data-i18n="lbl_url">Ссылка на запись</label>
          <div className="urlbox__cue" aria-hidden="true">
            <span id="urlCue" data-i18n="plc_url">https://www.twitch.tv/videos/...</span>
            <svg width="46" height="32" viewBox="0 0 46 32" fill="none">
              <path d="M4 4c15 0 27 8 33 21" stroke="#ff5fc4" strokeWidth="2.5" strokeLinecap="round"/>
              <path d="M28 22l10 4 1-10" stroke="#ff5fc4" strokeWidth="2.5"
                    strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </div>
          {/* Обёртка нужна ради прохода света по полю при вставке ссылки:
               у самого input не бывает ::after. */}
          <div className="urlbox__field" id="urlField">
            <input type="url" id="url" placeholder="https://www.twitch.tv/videos/..." />
          </div>
          <p className="hint" data-i18n="hint_url">Нужен адрес записи стрима, а не канала: twitch.tv/videos/12345. Enter запускает сразу, с параметрами ниже.</p>
          {/* Озвучка — только у видео YouTube с несколькими дорожками (свой
               дубляж автора или автодубляж). Пока сведений о видео нет или
               дорожка одна, блока нет: выбирать не из чего. */}
          <div className="dubbox" id="dubBox" hidden>
            <label htmlFor="audioLanguage" data-i18n="lbl_dub">Озвучка</label>
            <div className="dubbox__field"><select id="audioLanguage" /></div>
            <p className="hint" data-i18n="hint_dub">Звук готовых клипов. Лучшие моменты всё равно ищутся по оригиналу.</p>
          </div>
        </div>

        {/* —— пресеты —— */}
        <div>
          <h3 className="gcard__t" data-i18n="hdr_presets">С чего начать</h3>
          <div className="presets" id="presets">
            {/* Пресеты стоят по числу клипов: 1 → 3 → 5 → 10. Первый — один
                лучший момент записи: для того, кому нужен ровно один ролик. */}
            <button type="button" className="preset sketchy" data-preset="best" aria-pressed="false">
              <svg className="preset__ico" width="28" height="28" viewBox="0 0 28 28" fill="none" aria-hidden="true">
                <circle cx="14" cy="14" r="11" stroke="#5df2b3" strokeWidth="2"/>
                <circle cx="14" cy="14" r="5" stroke="#5df2b3" strokeWidth="2"/>
                <circle cx="14" cy="14" r="1.8" fill="#f4f1ea"/>
                <path d="M14 0.5v4.5M14 23v4.5M0.5 14h4.5M23 14h4.5" stroke="#f4f1ea" strokeWidth="2"/>
              </svg>
              <span>
                <span className="preset__name" data-i18n="preset_best_n">Лучший момент</span>
                <span className="preset__meta" data-i18n="preset_best_m">1 шт · 45 с · 9:16</span>
              </span>
            </button>
            <button type="button" className="preset sketchy" data-preset="shorts" aria-pressed="false">
              <svg className="preset__ico" width="22" height="30" viewBox="0 0 22 30" fill="none" aria-hidden="true">
                <rect x="1.5" y="1.5" width="19" height="27" stroke="#d8ff3e" strokeWidth="2"/>
                <rect x="5" y="20" width="12" height="3" fill="#ff5fc4"/>
                <rect x="7" y="25" width="8" height="2" fill="#f4f1ea"/>
              </svg>
              <span>
                <span className="preset__name" data-i18n="preset_1_n">Шортсы</span>
                <span className="preset__meta" data-i18n="preset_1_m">3 шт · 45 с · 9:16</span>
              </span>
            </button>
            <button type="button" className="preset sketchy" data-preset="classic" aria-pressed="false">
              <svg className="preset__ico" width="30" height="24" viewBox="0 0 30 24" fill="none" aria-hidden="true">
                <rect x="1.5" y="3.5" width="27" height="17" stroke="#3da9fc" strokeWidth="2"/>
                <path d="M12 9l7 3-7 3z" fill="#f4f1ea"/>
              </svg>
              <span>
                <span className="preset__name" data-i18n="preset_2_n">Хайлайты</span>
                <span className="preset__meta" data-i18n="preset_2_m">5 шт · 90 с · 16:9</span>
              </span>
            </button>
            <button type="button" className="preset sketchy" data-preset="quick" aria-pressed="false">
              <svg className="preset__ico" width="22" height="28" viewBox="0 0 22 28" fill="none" aria-hidden="true">
                <path d="M13 1L3 16h6l-2 11L19 11h-7z" fill="#ff4d2e"/>
              </svg>
              <span>
                <span className="preset__name" data-i18n="preset_3_n">Максимум</span>
                <span className="preset__meta" data-i18n="preset_3_m">10 шт · 60 с · 9:16</span>
              </span>
            </button>
          </div>
        </div>



        <div className="studio__row" id="studioRow">
          {/* —— сколько —— */}
          <fieldset className="gcard sketchy" id="whatCard">
            <legend className="vh" data-i18n="hdr_what">Сколько и какой длины</legend>

            {/* —— режим нарезки (встроенный) —— */}
            <div id="modeContainer" style={{  display: 'none',   borderBottom: '1px dashed rgba(255,255,255,0.15)',   paddingBottom: '20px',   marginBottom: '20px'}}>
              <h3 className="gcard__t" style={{  marginBottom: '15px'}} data-i18n="hdr_mode">Режим нарезки</h3>
              
              <div className="opts">
                <label className="opt">
                  <input type="radio" name="mode" defaultValue="highlights" className="vh" defaultChecked />
                  <span className="opt__box sketchy">
                    <span className="opt__name">
                      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#d8ff3e" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{  marginRight: '8px',   verticalAlign: 'middle'}}>
                        <polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>
                      </svg>
                      <span data-i18n="opt_highlights">Пики</span>
                    </span>
                    <span className="opt__hint" data-i18n="opt_highlights_desc">Лучшие моменты</span>
                  </span>
                </label>
                <label className="opt" id="optModeSeq">
                  <input type="radio" name="mode" defaultValue="sequential" className="vh" />
                  <span className="opt__box sketchy">
                    <span className="opt__name">
                      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#d8ff3e" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{  marginRight: '8px',   verticalAlign: 'middle'}}>
                        <rect x="3" y="5" width="4" height="14" rx="1"/>
                        <rect x="10" y="5" width="4" height="14" rx="1"/>
                        <rect x="17" y="5" width="4" height="14" rx="1"/>
                      </svg>
                      <span data-i18n="opt_sequential">Подряд</span>
                    </span>
                    <span className="opt__hint" data-i18n="opt_sequential_desc">С таймкода частями</span>
                  </span>
                </label>
                {/* Готовый Twitch Clip: один ролик по ссылке на клип, целиком.
                     Только у Twitch — видимость переключает legacy.js. */}
                <label className="opt hidden" id="optModeClip">
                  <input type="radio" name="mode" defaultValue="clip" className="vh" />
                  <span className="opt__box sketchy">
                    <span className="opt__name">
                      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#d8ff3e" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{  marginRight: '8px',   verticalAlign: 'middle'}}>
                        <rect x="3" y="6" width="18" height="12" rx="2"/>
                        <path d="M10 9.5l5 2.5-5 2.5z"/>
                      </svg>
                      <span data-i18n="opt_clip">Готовый клип</span>
                    </span>
                    <span className="opt__hint" data-i18n="opt_clip_desc">Один Twitch Clip по ссылке</span>
                  </span>
                </label>
              </div>
              
              <div id="seqTimelineBlock" style={{  marginTop: '15px',   display: 'none'}}>

                <div className="seqtl__player" id="seqPlayerWrap" hidden>
                  <div className="seqtl__player-frame" id="seqPlayerFrame">
                    <div id="seqPlayer"></div>
                    <img className="seqtl__player-thumb" id="seqPlayerThumb" alt="" aria-hidden="true" />
                  </div>
                  <button type="button" className="btn btn--ghost btn--sm seqtl__playerbtn seqtl__usebtn" id="seqUseHereBtn"
                          data-i18n="btn_seq_use_here">Взять текущий момент</button>
                </div>

                <div className="seqtl">
                  <div className="seqtl__track" id="seqTrack">
                    <div className="seqtl__heat" id="seqHeat" aria-hidden="true"></div>
                    <div className="seqtl__segs" id="seqSegs" aria-hidden="true"></div>
                    <div className="seqtl__marker" id="seqMarker" tabIndex="0" role="slider"
                         aria-valuemin="0" aria-valuenow="0" data-i18n-aria="js_seq_marker_aria"
                         aria-label="Точка старта нарезки">
                      <span className="seqtl__marker-pulse" aria-hidden="true"></span>
                    </div>
                  </div>
                  <div className="seqtl__legend">
                    <div className="seqtl__ticks" id="seqTicks" aria-hidden="true"></div>
                    <span className="seqtl__cursortime" id="seqCursorTime" aria-hidden="true">00:00:00</span>
                  </div>
                  <p className="seqtl__hint" id="seqHint" data-i18n="hint_seq_timeline_empty">Вставь ссылку на YouTube-видео выше — появится шкала для выбора точки старта.</p>
                  <button className="seqtl__retry" id="seqRetry" type="button" hidden
                          data-i18n="btn_seq_retry">Повторить проверку</button>

                  {/* На длинном видео (часы) N клипов по несколько десятков
                       секунд — доли процента шкалы, физически неразличимы на
                       общей полосе. Эта полоса — не навигация (для неё
                       остаётся трек выше), а зум на само окно клипов, всегда
                       в масштабе, где блоки видно и подписи читаются. Скрыта,
                       когда клипы и так занимают заметную часть шкалы. */}
                  <div className="seqtl__detail" id="seqDetail" hidden>
                    <p className="seqtl__detail-label" data-i18n="lbl_seq_detail">Клипы крупным планом</p>
                    <div className="seqtl__track seqtl__detailtrack" id="seqDetailTrack">
                      <div className="seqtl__segs" id="seqDetailSegs" aria-hidden="true"></div>
                    </div>
                    <div className="seqtl__ticks" id="seqDetailTicks" aria-hidden="true"></div>
                  </div>
                </div>

                <div className="gcard__row seqtl__foot">
                  <span className="seqtl__summary" id="seqSummary"></span>
                  <span className="seqtl__startin">
                    <label htmlFor="seqStartText" data-i18n="lbl_seq_start_manual">Старт</label>
                    <input type="text" id="seqStartText" className="seqtl__timeinput" defaultValue="00:00:00"
                           placeholder="чч:мм:сс" data-i18n-placeholder="plc_time" inputMode="numeric" autoComplete="off" spellCheck="false" />
                  </span>
                </div>

                <input type="hidden" id="seqStart" defaultValue="0" />
              </div>
            </div>

            <h3 className="gcard__t" id="whatTitle" aria-hidden="true" data-i18n="hdr_what">Сколько и какой длины</h3>

            <div className="gcard__row" id="topRow">
              <div>
                <label className="gcard__label" htmlFor="top" data-i18n="lbl_clips">Клипов за прогон</label>
                <div className="tally" id="tally" aria-hidden="true"></div>
              </div>
              <div className="stepper">
                <button type="button" className="stepper__btn" data-step="-1" data-target="top"
                        aria-label="Меньше клипов" data-i18n-aria="aria_less_clips">−</button>
                <input type="number" id="top" defaultValue="5" min="1" max="20" />
                <button type="button" className="stepper__btn" data-step="1" data-target="top"
                        aria-label="Больше клипов" data-i18n-aria="aria_more_clips">+</button>
              </div>
            </div>

            <div className="gcard__row" id="lenRow">
              <div style={{  flex: '1',   minWidth: '150px'}}>
                <label className="gcard__label" htmlFor="maxDuration" data-i18n="lbl_max_dur">Максимум на клип</label>
                <div className="lenbar" aria-hidden="true"><b id="lenFill"></b></div>
                <p className="metric" id="lenMetric" data-i18n="lbl_45c_shorts">45 c — влезает в Shorts</p>
              </div>
              <div className="stepper">
                <button type="button" className="stepper__btn" data-step="-5" data-target="maxDuration"
                        aria-label="Короче клип" data-i18n-aria="aria_shorter">−</button>
                <input type="number" id="maxDuration" defaultValue="45" min="5" max="180" step="5" />
                <button type="button" className="stepper__btn" data-step="5" data-target="maxDuration"
                        aria-label="Длиннее клип" data-i18n-aria="aria_longer">+</button>
              </div>
            </div>

            {/* Актуально только для «Подряд» — там текущее время играет роль
                 клипа целиком, а не всплеска чата, поэтому только там есть
                 что «дорезать» до конца фразы (см. mode == 'sequential' в
                 cutter.py). Скрыто, пока не выбран этот режим. */}
            <label className="tgl seqtl__dyntgl sketchy hidden" id="dynTgl">
              <input type="checkbox" id="dynamicDuration" className="vh" />
              <span className="tgl__sw" aria-hidden="true"></span>
              <span className="seqtl__dyntgl-ico" aria-hidden="true">
                <svg viewBox="0 0 20 20" fill="none">
                  <path d="M10 1.5l1.7 5.1 5.1 1.7-5.1 1.7L10 15.1l-1.7-5.1-5.1-1.7 5.1-1.7z" fill="#ff5fc4"/>
                  <path d="M16.3 14l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7z" fill="#ff5fc4" opacity=".7"/>
                </svg>
              </span>
              <span className="tgl__txt"><span data-i18n="tgl_dyndur_n">Динамическая обрезка</span>
                <small data-i18n="tgl_dyndur_h">Клип может стать немного длиннее заданного максимума, чтобы закончить предложение, а не оборвать его</small></span>
            </label>

            <p className="metric metric--sum" id="totalMetric" data-i18n="lbl_3m45s">Итого до 3 мин 45 с готового видео</p>
          </fieldset>

          {/* —— где искать: какую часть записи смотреть ——
               Twitch-параметры: пропуски меряются от начала стрима, задержка —
               от события до реакции чата. На YouTube карточка скрыта. */}
          <fieldset className="gcard sketchy" id="whereCard">
            <legend className="vh" data-i18n="hdr_where">Где искать на стриме</legend>
            <h3 className="gcard__t" aria-hidden="true" data-i18n="hdr_where">Где искать на стриме</h3>
            <p className="hint gcard__lead" data-i18n="hint_where_lead">В начале и в конце стрима обычно заставка и прощание — их лучше пропустить.</p>

            <div className="strip" aria-hidden="true">
              <div className="strip__cut" id="stripStart"></div>
              <div className="strip__live"></div>
              <div className="strip__cut strip__cut--end" id="stripEnd"></div>
              <span className="strip__tag strip__tag--a" id="stripTagA" data-i18n="lbl_5min">5 мин</span>
              <span className="strip__tag strip__tag--b" id="stripTagB">0</span>
            </div>

            <div className="gcard__row">
              <div>
                <label className="gcard__label" htmlFor="ignoreStart" data-i18n="lbl_ign_start">Пропустить с начала, сек</label>
                <div className="stepper">
                  <button type="button" className="stepper__btn" data-step="-30" data-target="ignoreStart"
                          aria-label="Пропустить меньше с начала" data-i18n-aria="aria_skip_less_start">−</button>
                  <input type="number" id="ignoreStart" defaultValue="300" min="0" max="7200" step="30" />
                  <button type="button" className="stepper__btn" data-step="30" data-target="ignoreStart"
                          aria-label="Пропустить больше с начала" data-i18n-aria="aria_skip_more_start">+</button>
                </div>
              </div>
              <div>
                <label className="gcard__label" htmlFor="ignoreEnd" data-i18n="lbl_ign_end">И с конца, сек</label>
                <div className="stepper">
                  <button type="button" className="stepper__btn" data-step="-30" data-target="ignoreEnd"
                          aria-label="Пропустить меньше с конца" data-i18n-aria="aria_skip_less_end">−</button>
                  <input type="number" id="ignoreEnd" defaultValue="0" min="0" max="7200" step="30" />
                  <button type="button" className="stepper__btn" data-step="30" data-target="ignoreEnd"
                          aria-label="Пропустить больше с конца" data-i18n-aria="aria_skip_more_end">+</button>
                </div>
              </div>
            </div>

            <details>
              <summary data-i18n="sum_delay">Тонкая настройка поиска</summary>
              <div>
                <label className="gcard__label" htmlFor="delay" data-i18n="lbl_delay">Задержка чата</label>
                <div className="slider-wrap">
                  <span className="slider-bubble" id="delayBubble">15 с</span>
                  <input type="range" className="slider" id="delay" defaultValue="15" min="0" max="60" step="1"
                         aria-describedby="delayHint" />
                  <div className="scale" aria-hidden="true"><span>0</span><span>30</span><span>60</span></div>
                </div>
                <p className="metric" id="delayHint" data-i18n="hint_delay_full">Через сколько секунд после события зрители начинают писать в чат. 15 с подходят почти всегда — меняйте, только если клипы стабильно начинаются раньше или позже самого события.</p>
              </div>
            </details>
          </fieldset>

          {/* —— как отбирать моменты ——
               Своя карточка на всю ширину ряда: у каждого варианта объяснение в
               две-три строки, и в половине ширины они складывались в высокую
               колонку, а слева оставалась пустота. В ряд плитки занимают одну
               строку. Как и «Где искать», метод что-то значит только на Twitch —
               на YouTube кандидатов ровно N, переставлять нечего, карточка скрыта. */}
          <fieldset className="gcard sketchy" id="methodCard">
            <legend className="vh" data-i18n="hdr_method">Как отбирать моменты</legend>
            <div className="mcard__head">
              <h3 className="gcard__t" aria-hidden="true" data-i18n="hdr_method">Как отбирать моменты</h3>
              <p className="hint" data-i18n="hint_method">Метод решает, какие из найденных всплесков станут клипами.</p>
            </div>

            <div className="mlist" id="methodList">
              <label className="mopt">
                <input type="radio" name="method" defaultValue="off" className="vh" defaultChecked
                       aria-labelledby="mName-chat" aria-describedby="mHint-chat" />
                <span className="mopt__box sketchy">
                  <span className="mopt__dot" aria-hidden="true"></span>
                  <span className="mopt__name" id="mName-chat" data-i18n="mopt_chat_name">По реакции чата</span>
                  <span className="mopt__tag mopt__tag--fast" aria-hidden="true">
                    <svg viewBox="0 0 12 12" fill="currentColor"><path d="M6.5 1L2 6.5h3l-.7 4.5L9 5H6l.5-4z"/></svg>
                    <span data-i18n="mopt_chat_tag">быстро</span>
                  </span>
                  <span className="mopt__hint" id="mHint-chat" data-i18n="mopt_chat_hint">Берём моменты, где чат взорвался сильнее всего. Работает на любом стриме без настройки — начните с него.</span>
                </span>
              </label>

              <label className="mopt" id="methodMl">
                <input type="radio" name="method" defaultValue="local_ml_only" className="vh"
                       aria-labelledby="mName-ml" aria-describedby="methodMlHint methodMlWhy" />
                <span className="mopt__box sketchy">
                  <span className="mopt__dot" aria-hidden="true"></span>
                  <span className="mopt__name" id="mName-ml" data-i18n="mopt_ml_name">Умный отбор</span>
                  <span className="mopt__tag mopt__tag--smart" aria-hidden="true">
                    <svg viewBox="0 0 20 20" fill="currentColor"><path d="M10 1.5l1.7 5.1 5.1 1.7-5.1 1.7L10 15.1l-1.7-5.1-5.1-1.7 5.1-1.7z"/></svg>
                    ML
                  </span>
                  <span className="mopt__hint" id="methodMlHint" data-i18n="mopt_ml_hint">Модель, обученная на оценках людей, пересматривает больше громких всплесков, чем нужно клипов, и оставляет самые смотрибельные. Насколько тщательно — выберите ниже.</span>
                  <span className="mopt__why hidden" id="methodMlWhy"><span data-i18n="mopt_ml_why">Сейчас недоступно: в этой установке нет обученной модели.</span><code className="dev-only" id="methodMlReason"></code></span>
                </span>
              </label>

              {/* Служебный, как и проверочная формула: нужен локальный Ollama с
                   моделью, и без него метод молча откатывается к порядку чата.
                   Обычному человеку такой вариант обещает больше, чем даёт. */}
              <label className="mopt dev-only" id="methodOllama">
                <input type="radio" name="method" defaultValue="ollama" className="vh"
                       aria-labelledby="mName-ai ollamaStatus" aria-describedby="mHint-ai" />
                <span className="mopt__box sketchy">
                  <span className="mopt__dot" aria-hidden="true"></span>
                  <span className="mopt__name" id="mName-ai" data-i18n="mopt_ai_name">AI-редактор</span>
                  <span className="mopt__tag" id="ollamaStatus" data-i18n="mopt_ai_status">Ollama · проверяю</span>
                  <span className="mopt__hint" id="mHint-ai" data-i18n="mopt_ai_hint">Нейросеть на вашем компьютере читает, о чём говорят в каждом моменте, и берёт понятные без контекста стрима. Самый медленный вариант.</span>
                </span>
              </label>

              <label className="mopt dev-only">
                <input type="radio" name="method" defaultValue="heuristic" className="vh"
                       aria-labelledby="mName-formula" aria-describedby="mHint-formula" />
                <span className="mopt__box sketchy">
                  <span className="mopt__dot" aria-hidden="true"></span>
                  <span className="mopt__name" id="mName-formula" data-i18n="mopt_formula_name">Проверочная формула</span>
                  <span className="mopt__tag mopt__tag--dev" aria-hidden="true">DEV</span>
                  <span className="mopt__hint" id="mHint-formula" data-i18n="mopt_formula_hint">Не AI: пересортировка по формуле 0,65·ранг + 0,20·доля реакций + 0,15·покрытие. Проверяет сам конвейер переранжирования.</span>
                </span>
              </label>
            </div>

            {/* Тщательность — только для «Умного отбора»: из скольких всплесков
                 модель выбирает клипы. Человеку нужен не множитель, а компромисс
                 «время ↔ выбор», поэтому три ступени словами, как у качества
                 видео (те же значки и цвета ступеней). Числа — только в DEV. */}
            <div className="depth hidden" id="depthBox">
              <div className="depth__head">
                <p className="gcard__label" id="depthLabel" data-i18n="depth_label">Тщательность умного отбора</p>
                <p className="hint" data-i18n="depth_hint">Чем тщательнее, тем больше моментов модель пересмотрит, прежде чем выбрать клипы, — и тем дольше анализ.</p>
              </div>
              <div className="depth__opts" role="radiogroup" aria-labelledby="depthLabel">
                <label className="dopt">
                  <input type="radio" name="mlDepth" defaultValue="fast" className="vh"
                         aria-describedby="dHint-fast" />
                  <span className="dopt__box sketchy">
                    <span className="dopt__name dopt__name--fast">
                      <svg viewBox="0 0 22 28" fill="currentColor" aria-hidden="true"><path d="M13 1L3 16h6l-2 11L19 11h-7z"/></svg>
                      <span data-i18n="dopt_fast_name">Быстро</span>
                    </span>
                    <span className="dopt__hint" id="dHint-fast" data-i18n="dopt_fast_hint">Меньше вариантов — результат раньше. Хорошо, когда на стриме много явных пиков.</span>
                    <span className="dopt__dev dev-only" data-i18n="dopt_fast_dev">пул ×4 клипа</span>
                  </span>
                </label>
                <label className="dopt">
                  <input type="radio" name="mlDepth" defaultValue="standard" className="vh" defaultChecked
                         aria-describedby="dHint-standard" />
                  <span className="dopt__box sketchy">
                    <span className="dopt__name dopt__name--rec">
                      <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M8 0l2.05 4.51L15 5.27l-3.5 3.64L12.4 14 8 11.6 3.6 14l.9-5.09L1 5.27l4.95-.76z"/></svg>
                      <span data-i18n="dopt_std_name">Стандарт</span>
                    </span>
                    <span className="dopt__hint" id="dHint-standard" data-i18n="dopt_std_hint">Баланс времени и выбора. Подходит почти всегда.</span>
                    <span className="dopt__dev dev-only" data-i18n="dopt_std_dev">пул ×6 клипов</span>
                  </span>
                </label>
                <label className="dopt">
                  <input type="radio" name="mlDepth" defaultValue="max" className="vh"
                         aria-describedby="dHint-max" />
                  <span className="dopt__box sketchy">
                    <span className="dopt__name dopt__name--pro">
                      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3" aria-hidden="true"><path d="M3 6l5-5 5 5-5 8z"/><path d="M3 6h10M5.5 6L8 1l2.5 5"/></svg>
                      <span data-i18n="dopt_max_name">Максимум</span>
                    </span>
                    <span className="dopt__hint" id="dHint-max" data-i18n="dopt_max_hint">Больше всего вариантов — найдёт и неочевидные моменты. Самый долгий анализ.</span>
                    <span className="dopt__dev dev-only" data-i18n="dopt_max_dev">пул ×8 клипов</span>
                  </span>
                </label>
              </div>
            </div>

            <p className="mnote hidden" id="methodNote" role="status"></p>

            <div className="lore-line hidden" id="loreLine">
              <span className="muted" id="loreStatus">Лор: источники ещё не проверены</span>
              <button type="button" className="btn btn--ghost btn--sm" id="refreshLore">Обновить лор</button>
            </div>

            {/* Служебные настройки метода: видны только в режиме разработчика.
                 Две независимые настройки — в две колонки, одной полосой. */}
            <div className="devzone dev-only" id="devZone">
              <span className="devzone__tag">DEV · сравнение и отладка</span>

              <label className="tgl" id="dualCutTgl">
                <input type="checkbox" id="dualCut" className="vh" aria-describedby="dualCutHint" />
                <span className="tgl__sw" aria-hidden="true"></span>
                <span className="tgl__txt"><span data-i18n="dual_cut_title">Нарезать двумя способами</span>
                  <small id="dualCutHint" data-i18n="dual_cut_hint">Топ чата и топ модели в одном прогоне: до 2×N клипов двумя группами, совпадения режутся один раз. Только для «Умного отбора».</small></span>
              </label>

              <div className="devzone__pool">
                <div>
                  <label className="gcard__label" htmlFor="candidateCount" data-i18n="lbl_candidate_count">Пул кандидатов</label>
                  <p className="hint" id="candidateCountHint" data-i18n="hint_candidate_count">Столько самых громких всплесков чата метод пересматривает, прежде чем оставить N клипов.</p>
                </div>
                <div className="stepper">
                  <button type="button" className="stepper__btn" data-step="-5" data-target="candidateCount"
                          aria-label="Меньше кандидатов" data-i18n-aria="aria_less_candidates">−</button>
                  <input type="number" id="candidateCount" defaultValue="20" min="5" max="200"
                         aria-describedby="candidateCountHint" />
                  <button type="button" className="stepper__btn" data-step="5" data-target="candidateCount"
                          aria-label="Больше кандидатов" data-i18n-aria="aria_more_candidates">+</button>
                </div>
              </div>

              {/* Чьим порядком режет умный отбор (поле model_track). Graded v3 не
                   прошла допуск и действующей не стала — здесь её проверяют на
                   живых записях. Сервер пускает к ней не всякого, кто видит DEV
                   (jobs/quota.dev_options), поэтому вариант включается, только
                   когда он ответил «можно» (legacy.js, loadStagedModel). Вне
                   умного отбора блок спит, как и «Нарезать двумя способами». */}
              <div className="devzone__model" id="mlModelBox">
                <div>
                  <p className="gcard__label" id="mlModelLabel" data-i18n="lbl_ml_model">Модель умного отбора</p>
                  <p className="hint" id="mlModelHint" data-i18n="hint_ml_model">Graded v3 не прошла допуск и не стала действующей — здесь её можно проверить на живых записях. Сравнивайте на записях, которых не было в обучении: на знакомой записи модель выглядит лучше, чем есть.</p>
                </div>
                <div className="mtrack" role="radiogroup" aria-labelledby="mlModelLabel">
                  <label className="mtrack__opt">
                    <input type="radio" name="mlModel" defaultValue="active" className="vh" defaultChecked />
                    <span className="mtrack__box" data-i18n="opt_ml_model_active">Действующая</span>
                  </label>
                  <label className="mtrack__opt">
                    <input type="radio" name="mlModel" defaultValue="staged_v3" className="vh"
                           aria-describedby="mlModelHint mlModelWhy" />
                    <span className="mtrack__box" data-i18n="opt_ml_model_v3">Graded v3 · эксперимент</span>
                  </label>
                </div>
                <p className="hint mtrack__why hidden" id="mlModelWhy" role="status"></p>
              </div>
            </div>
          </fieldset>
        </div>

        {/* —— как будет выглядеть —— */}
        <fieldset className="gcard sketchy">
          <legend className="vh" data-i18n="hdr_looks">Как это будет выглядеть</legend>
          <h3 className="gcard__t" aria-hidden="true" data-i18n="hdr_looks">Как это будет выглядеть</h3>

          {/* Качество видео — сегменты, а не карточки. Разрешение человек и так
               понимает: карточке хватает числа, ступени и веса файла. Скорость
               рендера и «куда подходит» раньше повторялись трижды (кикер,
               капсулы, выноска) — теперь они в самом сегменте: он раскрывается
               вниз при наведении, фокусе и выборе. Под рядом нет выноски,
               которая держала бы пустое место до первого наведения. */}
          <p className="gcard__label" id="resLabel" data-i18n="lbl_resolution">Качество видео</p>
          <div className="segs" id="resOpts" role="radiogroup" aria-labelledby="resLabel">
            <label className="seg seg--fast" data-res="480p">
              <input type="radio" name="resolution" defaultValue="480p" className="vh" aria-describedby="resMore-480" />
              <span className="seg__box sketchy">
                <svg className="seg__ico" viewBox="0 0 22 28" fill="currentColor" aria-hidden="true"><path d="M13 1L3 16h6l-2 11L19 11h-7z"/></svg>
                <span className="seg__name" data-i18n="opt_res_480_n">480p</span>
                <span className="seg__meta"><span data-i18n="badge_res_480">Быстро</span> · ~8 МБ</span>
                <span className="seg__more">
                  <span className="seg__more-in">
                    <span className="seg__more-txt" id="resMore-480" data-base="480" data-i18n="hint_res_480">Рендерится в 3× быстрее, файл около 8 МБ. Удобно проверить моменты и быстро скинуть в чат.</span>
                  </span>
                </span>
              </span>
            </label>
            <label className="seg seg--rec" data-res="720p">
              <input type="radio" name="resolution" defaultValue="720p" className="vh" aria-describedby="resMore-720" />
              <span className="seg__box sketchy">
                <svg className="seg__ico" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M8 0l2.05 4.51L15 5.27l-3.5 3.64L12.4 14 8 11.6 3.6 14l.9-5.09L1 5.27l4.95-.76z"/></svg>
                <span className="seg__name" data-i18n="opt_res_720_n">720p</span>
                <span className="seg__meta"><span data-i18n="badge_res_720">Оптимально</span> · ~20 МБ</span>
                <span className="seg__more">
                  <span className="seg__more-in">
                    <span className="seg__more-txt" id="resMore-720" data-base="720" data-i18n="hint_res_720">Оптимально для TikTok, Reels и Shorts: на телефоне выглядит чётко, а рендер идёт в 2× быстрее.</span>
                  </span>
                </span>
              </span>
            </label>
            <label className="seg seg--pro" data-res="1080p">
              <input type="radio" name="resolution" defaultValue="1080p" className="vh" aria-describedby="resMore-1080" />
              <span className="seg__box sketchy">
                <svg className="seg__ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3" aria-hidden="true"><path d="M3 6l5-5 5 5-5 8z"/><path d="M3 6h10M5.5 6L8 1l2.5 5"/></svg>
                <span className="seg__name" data-i18n="opt_res_1080_n">1080p</span>
                <span className="seg__meta"><span data-i18n="badge_res_1080">Исходник</span> · ~55 МБ</span>
                <span className="seg__more">
                  <span className="seg__more-in">
                    <span className="seg__more-txt" id="resMore-1080" data-base="1080" data-i18n="hint_res_1080">Исходное качество стрима без лишнего пережатия. Берите для YouTube, больших мониторов и чистого архива.</span>
                  </span>
                </span>
              </span>
            </label>
          </div>
          {/* Точность нарезки — не рубильник "хорошо/плохо" (алгоритм один и
               всегда включён), а компромисс скорость↔точность второго прохода.
               Стоит сразу под качеством видео — тот же тип решения "сколько
               времени тратим на обработку". Пояснение остаётся в самом
               сегменте: в отличие от разрешения, разницу «Обычная/Высокая»
               без него не угадать. */}
          <div id="qualityGroup" className="hidden">
            <p className="gcard__label" id="qualityLabel" data-i18n="lbl_cut_quality">Точность нарезки</p>
            <div className="segs" id="qualityOpts" role="radiogroup" aria-labelledby="qualityLabel">
              <label className="seg seg--fast seg--hinted">
                <input type="radio" name="cutQuality" defaultValue="standard" className="vh" aria-describedby="qHint-std" />
                <span className="seg__box sketchy">
                  <svg className="seg__ico" viewBox="0 0 22 28" fill="currentColor" aria-hidden="true"><path d="M13 1L3 16h6l-2 11L19 11h-7z"/></svg>
                  <span className="seg__name" data-i18n="opt_qstd_n">Обычная</span>
                  <span className="seg__tag" data-i18n="pill_qstd">Быстрее</span>
                  <span className="seg__meta" id="qHint-std" data-i18n="opt_qstd_h">Один проход анализа чата — точности хватает почти всегда</span>
                </span>
              </label>
              <label className="seg seg--pro seg--hinted">
                <input type="radio" name="cutQuality" defaultValue="deep" className="vh" aria-describedby="qHint-deep" />
                <span className="seg__box sketchy">
                  <svg className="seg__ico" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.3" aria-hidden="true"><circle cx="6" cy="6" r="4.5"/><circle cx="6" cy="6" r="1.3" fill="currentColor" stroke="none"/></svg>
                  <span className="seg__name" data-i18n="opt_qdeep_n">Высокая</span>
                  <span className="seg__tag" data-i18n="pill_qdeep">+1 проход</span>
                  <span className="seg__meta" id="qHint-deep" data-i18n="opt_qdeep_h">Плюс второй проход с шагом 5 секунд — точнее ловит пик реакции</span>
                </span>
              </label>
            </div>
          </div>

          <div id="formatGroup" className="hidden">
          <p className="gcard__label" id="vertLabel" data-i18n="lbl_format">Формат видео</p>
          <div className="opts" id="vertOpts" role="radiogroup" aria-labelledby="vertLabel">
            <label className="opt">
              <input type="radio" name="vertical" defaultValue="off" className="vh" />
              <span className="opt__box sketchy">
                <svg className="opt__art" viewBox="0 0 120 72" aria-hidden="true">
                  <rect x="6" y="8" width="108" height="56" fill="#16161d"/>
                  <circle cx="60" cy="32" r="9" fill="#f4f1ea"/>
                  <rect x="44" y="45" width="32" height="19" rx="6" fill="#3da9fc"/>
                </svg>
                <span className="opt__name" data-i18n="opt_raw_n">Как есть</span>
                <span className="opt__hint" id="optRawHint" data-i18n="opt_raw_h">16:9 — исходный кадр без изменений</span>
              </span>
            </label>
            <label className="opt">
              <input type="radio" name="vertical" defaultValue="blur" className="vh" />
              <span className="opt__box sketchy">
                <svg className="opt__art" viewBox="0 0 120 72" aria-hidden="true">
                  <rect x="6" y="8" width="108" height="56" fill="#16161d"/>
                  <rect x="6" y="8" width="32" height="56" fill="#3da9fc" opacity=".3"/>
                  <rect x="82" y="8" width="32" height="56" fill="#3da9fc" opacity=".3"/>
                  <rect x="38" y="8" width="44" height="56" fill="#0c0c10"/>
                  <circle cx="60" cy="30" r="8" fill="#f4f1ea"/>
                  <rect x="47" y="42" width="26" height="22" rx="6" fill="#3da9fc"/>
                </svg>
                <span className="opt__name" data-i18n="opt_blur_n">Размытые поля</span>
                <span className="opt__hint" data-i18n="opt_blur_h">9:16 — кадр целиком, фон дорисован блюром</span>
              </span>
            </label>
            <label className="opt">
              <input type="radio" name="vertical" defaultValue="crop" className="vh" />
              <span className="opt__box sketchy">
                <svg className="opt__art" viewBox="0 0 120 72" aria-hidden="true">
                  <rect x="6" y="8" width="108" height="56" fill="#16161d" opacity=".4"/>
                  <rect x="38" y="8" width="44" height="56" fill="#0c0c10"/>
                  <circle cx="60" cy="30" r="8" fill="#f4f1ea"/>
                  <rect x="47" y="42" width="26" height="22" rx="6" fill="#3da9fc"/>
                  <path d="M38 15V9h7M82 15V9h-7M38 57v6h7M82 57v6h-7" stroke="#d8ff3e"
                        strokeWidth="2.5" fill="none"/>
                </svg>
                <span className="opt__name" data-i18n="opt_crop_n">Обрезка по центру</span>
                <span className="opt__hint" data-i18n="opt_crop_h">9:16 — режем края, картинка крупнее</span>
              </span>
            </label>
            <label className="opt">
              <input type="radio" name="vertical" defaultValue="auto" className="vh" />
              <span className="opt__box sketchy">
                <svg className="opt__art" viewBox="0 0 120 72" aria-hidden="true">
                  <rect x="6" y="8" width="108" height="56" fill="#16161d" opacity=".4"/>
                  <rect x="38" y="8" width="44" height="56" fill="#0c0c10"/>
                  <circle cx="60" cy="30" r="8" fill="#f4f1ea"/>
                  <rect x="47" y="42" width="26" height="22" rx="6" fill="#3da9fc"/>
                  <rect x="48" y="18" width="24" height="24" fill="none" stroke="#d8ff3e"
                        strokeWidth="2" strokeDasharray="4 3"/>
                  <path d="M96 18l2.2 5.3 5.3 2.2-5.3 2.2L96 33l-2.2-5.3-5.3-2.2 5.3-2.2z" fill="#ff5fc4"/>
                </svg>
                <span className="opt__name" data-i18n="opt_auto_n">Автоматически</span>
                <span className="opt__hint" data-i18n="opt_auto_h">9:16 — вебка + экран для игр, либо слежение за лицом и действием</span>
              </span>
            </label>
          </div>
          {/* Умное кадрирование требует opencv и модель YuNet, а они
               необязательны. Без них режим не падает, а тихо сводится к
               размытым полям — то есть человек выбирает одно, получает другое
               и не понимает почему. Форма говорит об этом сама. */}
          <p className="subs-warn hidden" id="facesWarn" role="status"></p>
          </div>

          {/* Субтитры в форме больше не выбираются (план 2026-10-07, этап 6):
               нарезка отдаёт чистые клипы, а включить субтитры, выбрать стиль
               и положение можно у каждого клипа в окне — вкладка «Субтитры»,
               с живым предпросмотром. Группа осталась шагом формы: под ней
               же предупреждение, если в сборке нет распознавания речи. */}
          <div id="subsGroup" className="hidden">
            <p className="subs-note" id="subsNote" data-i18n="note_subs_after">
              Субтитры, их стиль и положение настраиваются у каждого клипа после нарезки.
            </p>
            <p className="subs-warn hidden" id="subsWarn" role="status"></p>
          </div>

          {/* Выбора модели распознавания речи здесь больше нет: старая (small)
              снята, работаем только на large-v3-turbo. Выбор из одного
              варианта — не выбор, поэтому ушёл и сам блок. */}

          {/* Подпись автора записи: «twitch: ninja», «youtube: MrBeast».
              Уходит в метаданные mp4 и в готовый текст описания у каждого
              клипа. Вне группы субтитров намеренно: она к субтитрам отношения
              не имеет и нужна при любом их выборе. */}
          <div className="subs-lead credit-lead">
            <label className="tgl">
              <input type="checkbox" id="sourceCredit" className="vh" />
              <span className="tgl__sw" aria-hidden="true"></span>
              <span className="tgl__txt"><span data-i18n="tgl_credit_n">Указать автора в описании</span>
                <small id="sourceCreditHint" data-i18n="tgl_credit_h">Например «twitch: ninja» — в файле и в тексте для публикации</small></span>
            </label>
          </div>

        </fieldset>
      </div>

      <div className="run-actions hidden" id="runActions">
        <button className="btn" id="startBtn" onClick={() => window.startJob && window.startJob()} data-i18n="btn_start">Запустить</button>
        <span className="muted" data-i18n="note_start">Время зависит от записи и загрузки сервера. После запуска покажем статус очереди и ход обработки.</span>
        {/* Остаток минут и цена этой записи — до нажатия (этап 5, quotaForm.js).
            Скрыта у гостя и у локального инструмента: там считать нечего. */}
        <p className="quota-line" id="quotaLine" hidden aria-live="polite"></p>
        {/* Почему нарезка не началась — там, где нажали кнопку. Раньше отказ
            появлялся плашкой в начале раздела, а кнопка стоит в самом низу
            длинной формы: человек жал, ничего не происходило, а объяснение
            висело за экраном вверху. Здесь оно появляется прямо под кнопкой,
            которую только что нажали, — значит, в поле зрения. */}
        <p className="run-error hidden" id="startError" role="alert"></p>
      </div>
    </div>

    {/* ————— STATUS ————— */}
    <div className="panel hidden" id="status-section" aria-live="polite">
      <div className="panel__head">
        <span className="panel__title" data-i18n="panel_status">Статус</span>
        <button id="cancelBtn" className="btn btn--sm btn--ghost" onClick={() => window.cancelCurrentJob && window.cancelCurrentJob()} style={{  display: 'none',   marginLeft: 'auto',   color: '#ff4d2e',   border: '1px solid #ff4d2e',   padding: '2px 10px',   borderRadius: '4px',   cursor: 'pointer'}} data-i18n="btn_cancel">Остановить</button>
      </div>

      <div className="stage-row">
        <span className="stage-name" id="stageName">
          <svg className="stage-x" width="26" height="26" viewBox="0 0 26 26" fill="none" aria-hidden="true">
            <path d="M4.5 4C10 9.5 16 15.5 21.5 21.5" stroke="#ff4d2e" strokeWidth="2.6"
                  strokeLinecap="round"/>
            <path d="M21.5 4.5C16 10 10 16 4 21.5" stroke="#ff4d2e" strokeWidth="2.6"
                  strokeLinecap="round"/>
          </svg>
          <span id="stageText">—</span>
        </span>
        {/* Часы тикают каждую секунду, а вся панель — aria-live. Читалке
             это дало бы объявление раз в секунду поверх осмысленных, поэтому
             группа спрятана от неё: этап и процент остаются озвученными. */}
        <span className="stage-meta" aria-hidden="true">
          <span className="stage-time" id="stageTime">0:00</span>
          <span className="stage-pct" id="stagePct">0%</span>
        </span>
      </div>
      <div className="bar"><div id="barFill"></div></div>
      <p className="stage-detail hidden" id="stageDetail"></p>
      {/* Прогон идёт на сервере, а не во вкладке: её можно закрыть, и об
          этом стоит сказать прямо. После перезахода строка говорит ещё и
          то, что это тот же прогон, а не новый (план 2026-10-07). */}
      <p className="run-note hidden" id="runNote"></p>

      {/* Подпись шага — во вложенном span: setLanguage меняет textContent
           у элемента с data-i18n, а у <li> оба псевдоэлемента уже заняты
           кружком и линией. Псевдоэлемент span рисует кольцо текущего шага. */}
      <ul className="steps" id="steps">
        <li data-stage="resolving"><span data-i18n="step_info">Информация об источнике</span></li>
        <li data-stage="scanning"><span id="stepScan" data-i18n="step_scan">Сканирование чата</span></li>
        <li data-stage="scoring"><span data-i18n="step_score">Анализ активности</span></li>
        <li data-stage="refining"><span data-i18n="step_refine">Уточнение</span></li>
        <li data-stage="cutting"><span data-i18n="step_cut">Нарезка</span></li>
        <li data-stage="publishing"><span data-i18n="status_publishing">Публикация клипов</span></li>
        <li data-stage="done"><span data-i18n="step_done">Готово</span></li>
      </ul>

      <div className="stats" id="stats"></div>

      {/* Два корешка в одну строку, поровну по ширине, и общая полка под ними.
          Ни график, ни журнал не нужны большинству — обоим место в закрытом
          виде, а открытым бывает только один: это не два независимых блока, а
          один переключаемый.

          Раскрыто это кнопками с aria-expanded, а не tablist: у настоящего
          tablist всегда есть выбранная вкладка, здесь же законное состояние —
          когда закрыты обе. */}
      <div className="reveal" id="statusReveal">
        <div className="reveal__tabs">
          {/* Корешок — плитка-значок, название, справа шеврон в круге (тот
              же, что у раскрытия нарезок в истории). Значок различает два
              корешка с одного взгляда: кривая пиков и строки журнала. */}
          <button type="button" className="reveal__tab hidden" id="tabPeaks"
                  aria-expanded="false" aria-controls="panePeaks">
            <span className="reveal__tab-ico" aria-hidden="true">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                   strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M2 18h3l3-7 3 4 4-11 3 9 4 5" />
              </svg>
            </span>
            <span className="reveal__tab-name" data-i18n="summary_peaks">График вовлечённости</span>
            {/* Число пиков вместо словесной сводки: она не влезает в половину
                ширины, а плюрализация («1 пик / 2 пика / 5 пиков») на семи
                языках не стоит того, что сообщает. Подробности — в полке. */}
            <span className="reveal__tab-count" id="momentsCount" aria-hidden="true"></span>
            <span className="reveal__tab-chev" aria-hidden="true">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                   strokeWidth="2.8" strokeLinecap="round" strokeLinejoin="round">
                <path d="M6 9l6 6 6-6" />
              </svg>
            </span>
          </button>
          <button type="button" className="reveal__tab" id="tabLog"
                  aria-expanded="false" aria-controls="paneLog">
            <span className="reveal__tab-ico" aria-hidden="true">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                   strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M4 7l4 3.5L4 14" />
                <path d="M11 15h9M4 19h16" />
              </svg>
            </span>
            <span className="reveal__tab-name" data-i18n="summary_log">Журнал работы</span>
            <span className="reveal__tab-chev" aria-hidden="true">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                   strokeWidth="2.8" strokeLinecap="round" strokeLinejoin="round">
                <path d="M6 9l6 6 6-6" />
              </svg>
            </span>
          </button>
        </div>

        <div className="reveal__pane hidden" id="panePeaks" role="region"
             aria-labelledby="tabPeaks">
        {/* График отвечает на три вопроса сверху вниз. Шапка: что за кривая
            и как её читать (заголовок зависит от источника — чат Twitch или
            повторы YouTube). Рамка: сама запись, номера моментов над ней и
            яркие отрезки там, где вырезаны клипы. Строка под осью: подробности
            выбранного момента и кнопка, которая открывает его клип, — то же,
            что раньше было доступно только наведением. */}
        <div className="peakchart" id="momentsRail">
          <div className="peakchart__head">
            <div className="peakchart__intro">
              <p className="peakchart__title" id="momentsTitle" data-i18n="moments_title">Активность по ходу записи</p>
              <p className="peakchart__lede" id="momentsLede"></p>
            </div>
            <ul className="peakchart__legend">
              <li>
                <i className="peakchart__key peakchart__key--curve" aria-hidden="true"></i>
                <span id="momentsKeyCurve" data-i18n="moments_key_curve">Активность</span>
              </li>
              <li>
                <i className="peakchart__key peakchart__key--clip" aria-hidden="true"></i>
                <span data-i18n="peaks_key_clip">Отрезок клипа</span>
              </li>
              <li>
                <i className="peakchart__key peakchart__key--typical" aria-hidden="true"></i>
                <span data-i18n="peaks_key_typical">Обычный уровень</span>
              </li>
            </ul>
          </div>

          <div className="peakchart__frame" id="momentsFrame">
            <div className="peakchart__spot" id="momentsSpot" aria-hidden="true"></div>
            <svg className="peakchart__svg" viewBox="0 0 1000 100"
                 preserveAspectRatio="none" aria-hidden="true" focusable="false">
              <defs>
                <linearGradient id="peakFill" x1="0" y1="0" x2="0" y2="1">
                  <stop className="peakchart__stop-a" offset="0%" />
                  <stop className="peakchart__stop-b" offset="100%" />
                </linearGradient>
                {/* Заливка внутри окон клипов: та же кривая, но ярче — видно,
                    какие куски записи стали клипами. */}
                <linearGradient id="peakFillClip" x1="0" y1="0" x2="0" y2="1">
                  <stop className="peakchart__stop-clip-a" offset="0%" />
                  <stop className="peakchart__stop-clip-b" offset="100%" />
                </linearGradient>
              </defs>
              <g id="momentsPlot"></g>
            </svg>
            <div className="peakchart__pins" id="momentsTrack"></div>
            <div className="peakchart__cursor" id="momentsCursor" hidden aria-hidden="true">
              <span className="peakchart__tag">
                <span className="peakchart__tag-time" id="momentsCursorTime"></span>
                <span className="peakchart__tag-level" id="momentsCursorLevel"></span>
              </span>
            </div>
          </div>
          <div className="peakchart__axis" id="momentsAxis" aria-hidden="true"></div>

          <div className="peakchart__detail">
            <div className="peakchart__nav">
              <button type="button" className="peakchart__step" id="momentsPrev" data-step="-1"
                      aria-label="Предыдущий момент" data-i18n-aria="peaks_prev">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                     strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M15 6l-6 6 6 6" />
                </svg>
              </button>
              <button type="button" className="peakchart__step" id="momentsNext" data-step="1"
                      aria-label="Следующий момент" data-i18n-aria="peaks_next">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                     strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M9 6l6 6-6 6" />
                </svg>
              </button>
            </div>
            <output className="peakchart__readout" id="momentsReadout" aria-live="polite"></output>
            <button type="button" className="peakchart__open" id="momentsOpen" hidden>
              <span data-i18n="peaks_open">Открыть клип</span>
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                   strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M7 17L17 7M9 7h8v8" />
              </svg>
            </button>
          </div>
        </div>
        </div>

        <div className="reveal__pane hidden" id="paneLog" role="region"
             aria-labelledby="tabLog">
          <pre id="log"></pre>
        </div>
      </div>
    </div>

    {/* ————— RESULTS —————
         Два слоя вместо одного списка. Раньше карточки стояли сеткой, и первая
         получала всю ширину: только в ней плеер и разбор помещались рядом, а
         остальные ужимались до колонки в 220px, куда не влезают ни превью, ни
         девять ручек оформления. Перекос убран не понижением первой карточки, а
         тем, что просторную раскладку по требованию получает любая.

         Дек — только навигация: одинаковые плитки, ни одного контрола, кроме
         самой плитки. Сцена — рабочая поверхность: в неё переехал ТОТ ЖЕ
         #clipsList, и карточка в окне — это не копия, а сам узел. Поэтому
         прожиг, оценка, ручки оформления и связь карточек-близнецов остались
         нетронутыми: обработчики делегированы на document и ищут .clip. */}
    <div className="panel hidden" id="clips-section">
      {/* Шапка результата — один акцент на весь блок: число готовых клипов
           кислотным, с мазком маркера. Оно подпрыгивает, когда приходит
           очередной клип, — нарезка видна живой, а не застывшим списком.
           Под заголовком — итог прогона тихой моно-строкой (legacy.js:
           renderVerdict), справа — единственное действие раздела. Линия снизу
           с кислотным отрезком прорисовывается, когда раздел появляется. */}
      <div className="panel__head clipshead">
        <div className="clipshead__main">
          <h2 className="clipshead__title">
            <span data-i18n="panel_clips">Готовые клипы</span>
            <span className="clipshead__count" id="clipsCount"></span>
          </h2>
          {/* Вердикт прогона: формат назван один раз и до карточек, чтобы не
               приходилось выводить его из того, какой плеер шире. */}
          <div className="verdict" id="clipsVerdict"></div>
        </div>
        <div className="panel__title-group clipshead__acts">
          <button type="button" className="btn btn--burn-all" id="burnAllTitlesBtn"
                  title="Вшить оформление во все клипы, где оно ещё не вшито. Прежние версии сохранятся"
                  data-i18n-title="js_burn_all_title"
                  data-i18n="js_burn_all_btn">
            Вшить во все клипы
          </button>
        </div>
      </div>
      {/* Дорезка к готовому прогону: «ещё клипы» и выбор момента вручную.
           Скрыта, пока набор менять нельзя (legacy.js: syncManage). В режиме
           «подряд» кнопка дорезает следующие части, а выбора момента нет. */}
      <div className="clipbar" id="clipManageBar" hidden>
        <button type="button" className="clipbar__add" id="clipAddBtn"
                data-i18n="js_clip_add">+ Ещё клип</button>
        <select className="clipbar__count" id="clipAddCount"
                data-i18n-aria="js_clip_add_count" aria-label="Сколько клипов дорезать">
          <option value="1">1</option>
          <option value="2">2</option>
          <option value="3">3</option>
          <option value="5">5</option>
        </select>
        <button type="button" className="clipbar__pick" id="clipPickBtn"
                aria-expanded="false" aria-controls="clipMoments"
                data-i18n="js_clip_pick">Выбрать момент…</button>
      </div>
      <div className="clipmoments" id="clipMoments" hidden></div>
      <div className="clipdeck" id="clipDeck"></div>

      {/* Окно правки — общее с вкладкой истории, см. ClipStage.jsx. */}
      <ClipStage />
    </div>

    {/* ————— PLOT ————— */}
    {/* Картинка из matplotlib (engagement_plot.png) показывает тот же ряд, что
        график вовлечённости в панели статуса, только статично и с подписями
        для отладки: базовая линия, z каждого пика. Человеку, который режет
        клипы, это второй экземпляр того же графика, поэтому панель видна
        только в режиме разработчика. */}
    <div className="panel hidden dev-only" id="plot-section">
      <div className="panel__head">
        <span className="panel__title" data-i18n="panel_plot">График вовлечённости</span>
        <span className="chip" data-i18n="chip_why">почему выбраны эти моменты</span>
      </div>
      <img id="plotImg" alt="График сигнала зрителей по всей длине записи" data-i18n-alt="alt_plot" />
    </div>
  </div>
</section>
    </>
  );
}
