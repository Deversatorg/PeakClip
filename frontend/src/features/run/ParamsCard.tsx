import { useState } from 'react'
import { rerankerValue, STREAM_MAX_DURATION, usesChatScan, type RunFormState } from './formModel'
import { useI18n } from '../../useI18n'
import { useDevMode } from '../../useDevMode'
import { useHealth } from './useHealth'
import { ModeSelector } from './SourceCard'

/** Потолки тарифа (quotaForm.js applyLimits): без тарифа — 20 клипов и 1080p. */
export interface PlanLimits { maxClips: number; maxHeight: number }
const NO_LIMITS: PlanLimits = { maxClips: 20, maxHeight: 1080 }

type Props = {
  state: RunFormState
  onChange: (patch: Partial<RunFormState>) => void
  limits?: PlanLimits
  liveEnabled?: boolean
}

const PRESETS: Record<string, Partial<RunFormState>> = {
  best: { top: 1, maxDuration: 45, ignoreStart: 300, ignoreEnd: 0, delay: 15, vertical: 'blur', cutQuality: 'deep' },
  shorts: { top: 3, maxDuration: 45, ignoreStart: 300, ignoreEnd: 0, delay: 15, vertical: 'blur', cutQuality: 'deep' },
  classic: { top: 5, maxDuration: 90, ignoreStart: 300, ignoreEnd: 0, delay: 15, vertical: 'off', cutQuality: 'deep' },
  quick: { top: 10, maxDuration: 60, ignoreStart: 300, ignoreEnd: 0, delay: 15, vertical: 'blur', cutQuality: 'deep' },
}

const PRESET_LABELS = [
  ['best', 'preset_best_n', 'Лучший момент', 'preset_best_m', '1 шт · 45 с · 9:16'],
  ['shorts', 'preset_1_n', 'Шортсы', 'preset_1_m', '3 шт · 45 с · 9:16'],
  ['classic', 'preset_2_n', 'Хайлайты', 'preset_2_m', '5 шт · 90 с · 16:9'],
  ['quick', 'preset_3_n', 'Максимум', 'preset_3_m', '10 шт · 60 с · 9:16'],
] as const

const stepLabels = {
  top: ['aria_less_clips', 'aria_more_clips', 'Меньше клипов', 'Больше клипов'],
  maxDuration: ['aria_shorter', 'aria_longer', 'Короче клип', 'Длиннее клип'],
  ignoreStart: ['aria_skip_less_start', 'aria_skip_more_start', 'Пропустить меньше с начала', 'Пропустить больше с начала'],
  ignoreEnd: ['aria_skip_less_end', 'aria_skip_more_end', 'Пропустить меньше с конца', 'Пропустить больше с конца'],
} as const

export default function ParamsCard({ state, onChange, limits = NO_LIMITS, liveEnabled = false }: Props) {
  const { t } = useI18n()
  const devMode = useDevMode()
  const health = useHealth()
  const [revealed, setRevealed] = useState(false)
  const [presetExpanded, setPresetExpanded] = useState(false)
  const scan = usesChatScan(state)
  const live = state.mode === 'stream'
  const clip = state.platform === 'twitch' && state.mode === 'clip'
  const facesStatus = health.data?.faces_status as { opencv?: boolean; model?: boolean } | undefined
  const asdProblems = health.data?.asd_problems as Record<string, string> | undefined
  const faceWarning = health.data?.faces === false
    ? facesStatus?.opencv === true && facesStatus.model === false
      ? `${t('js_faces_no_model', 'Слежение за лицом выключено: нет модели YuNet.')} ${facesStatus ? 'bin/models/face_detection_yunet_2023mar.onnx' : ''}`
      : `${t('js_faces_no_cv', 'Слежение за лицом выключено. «Умный 9:16» сейчас даёт размытые поля.')} ${facesStatus && (facesStatus.opencv !== undefined || facesStatus.model !== undefined) ? 'docker compose up -d --build' : ''}`
    : health.data?.asd === false
      ? `${t('js_asd_unavailable', 'Слежение за говорящим выключено.')} ${asdProblems ? Object.entries(asdProblems).map(([part, why]) => `${part}: ${why}`).join('; ') : ''}`
      : ''
  const seconds = (value: number) => value < 60 ? `${value} ${t('js_sec', 'с')}`
    : `${Math.floor(value / 60)} ${t('js_min', 'мин')}${value % 60 ? ` ${value % 60} ${t('js_sec', 'с')}` : ''}`
  const cutWidth = (value: number) => value > 0 ? `${Math.min(38, Math.max(2, 38 * Math.sqrt(value / 7200)))}%` : '0%'
  const clipCount = rerankerValue(state, devMode) === 'local_ml' ? 2 * state.top : state.top
  const chosen = (key: 'resolution' | 'cutQuality' | 'vertical') => Boolean(state[key])
  const matchesPreset = (preset: Partial<RunFormState>) => Object.entries(preset)
    .every(([key, value]) => state[key as keyof RunFormState] === value)
  const revealLooks = () => setRevealed(true)
  const selectLook = (key: 'resolution' | 'cutQuality' | 'vertical', value: string) => {
    onChange({ [key]: value })
    revealLooks()
  }

  function stepper(id: 'top' | 'maxDuration' | 'ignoreStart' | 'ignoreEnd',
    labelKey: string, fallback: string, min: number, max: number, step: number) {
    const value = state[id]
    return <div className="gcard__row" id={id === 'top' ? 'topRow' : id === 'maxDuration' ? 'lenRow' : undefined}>
      <div><label className="gcard__label" htmlFor={id}>{t(labelKey, fallback)}</label>
        {id === 'top' && <div className="tally" id="tally" aria-hidden="true">{Array.from({ length: Math.max(0, Math.min(clipCount, 20)) }, (_, index) => <i key={index} />)}</div>}
        {id === 'maxDuration' && <div className="lenbar" aria-hidden="true"><b style={{ width: `${Math.min(100, Math.max(0, value / 180 * 100))}%` }} /></div>}
        {id === 'maxDuration' && <p className="metric" id="lenMetric">{seconds(value)}{t(value <= 60 ? 'js_len_shorts' : 'js_len_youtube', value <= 60 ? ' — влезает в Shorts и Reels' : ' — длиннее ленты, ближе к YouTube')}</p>}
      </div>
      <div className="stepper">
        <button type="button" className="stepper__btn" aria-label={t(stepLabels[id][0], stepLabels[id][2])}
          onClick={() => onChange({ [id]: Math.max(min, value - step) })}>−</button>
        <input id={id} type="number" value={Number.isFinite(value) ? value : ''} min={min} max={max} step={step}
          onChange={event => onChange({ [id]: event.currentTarget.value === '' ? 0 : Number(event.currentTarget.value) })} />
        <button type="button" className="stepper__btn" aria-label={t(stepLabels[id][1], stepLabels[id][3])}
          onClick={() => onChange({ [id]: Math.min(max, value + step) })}>+</button>
      </div>
    </div>
  }

  return <>
    {!live && <div className="run-presets">
      <h3 className="gcard__t">{t('hdr_presets', 'С чего начать')}</h3>
      <div className="presets" id="presets">
        {PRESET_LABELS.map(([id, nameKey, name, metaKey, meta]) => <button key={id} type="button"
          className={'preset sketchy' + (matchesPreset(PRESETS[id]!) ? ' is-on' : '')} data-preset={id}
          aria-pressed={matchesPreset(PRESETS[id]!)}
          onClick={() => { onChange(PRESETS[id]!); revealLooks(); setPresetExpanded(true) }}>
          <span className="preset__name">{t(nameKey, name)}</span>
          <span className="preset__meta">{t(metaKey, meta)}</span>
        </button>)}
      </div>
    </div>}

    <fieldset className={`gcard sketchy${!scan ? ' is-full' : ''}`} id="whatCard">
      <legend className="vh">{t('hdr_what', 'Сколько и какой длины')}</legend>
      <ModeSelector state={state} onChange={onChange} liveEnabled={liveEnabled} />
      {!clip && <h3 className="gcard__t" id="whatTitle">{t('hdr_what', 'Сколько и какой длины')}</h3>}
      <div className="params">
        {live && <p className="metric">{t('stream_density', '10 клипов в час')}</p>}
        {!clip && !live && stepper('top', 'lbl_clips', 'Клипов за прогон', 1, limits.maxClips, 1)}
        {!clip && stepper('maxDuration', 'lbl_max_dur', 'Максимум на клип', 5, live ? STREAM_MAX_DURATION : 180, 5)}
      </div>
      {!clip && !live && <p className="metric metric--sum" id="totalMetric">{t('js_total_up_to', 'Итого до ')}{seconds(clipCount * state.maxDuration)}{t('js_ready_video', ' готового видео')}</p>}
      {state.platform === 'youtube' && state.mode === 'sequential' && <label className="tgl seqtl__dyntgl" id="dynTgl">
        <input id="dynamicDuration" type="checkbox" className="vh" checked={state.dynamicDuration}
          onChange={event => onChange({ dynamicDuration: event.currentTarget.checked })} />
        <span className="tgl__sw" aria-hidden="true" />
        <span className="tgl__txt">{t('tgl_dyndur_n', 'Динамическая обрезка')}</span>
      </label>}
    </fieldset>

    {scan && <fieldset className="gcard sketchy" id="whereCard">
      <legend className="vh">{t('hdr_where', 'Где искать на стриме')}</legend>
      <h3 className="gcard__t" aria-hidden="true">{t('hdr_where', 'Где искать на стриме')}</h3>
      <p className="hint gcard__lead">{t('hint_where_lead', 'В начале и в конце стрима обычно заставка и прощание — их лучше пропустить.')}</p>
      <div className="strip" aria-hidden="true">
        <div className={`strip__cut${state.ignoreStart === 0 ? ' is-zero' : ''}`} id="stripStart" style={{ width: cutWidth(state.ignoreStart) }} />
        <div className="strip__live" />
        <div className={`strip__cut strip__cut--end${state.ignoreEnd === 0 ? ' is-zero' : ''}`} id="stripEnd" style={{ width: cutWidth(state.ignoreEnd) }} />
        <span className={`strip__tag strip__tag--a${state.ignoreStart === 0 ? ' is-zero' : ''}`} id="stripTagA">{state.ignoreStart ? seconds(state.ignoreStart) : t('js_strip_start', 'с начала')}</span>
        <span className={`strip__tag strip__tag--b${state.ignoreEnd === 0 ? ' is-zero' : ''}`} id="stripTagB">{state.ignoreEnd ? seconds(state.ignoreEnd) : t('js_strip_end', 'до конца')}</span>
      </div>
      <div className="gcard__row">
        {stepper('ignoreStart', 'lbl_ign_start', 'Пропустить с начала, сек', 0, 7200, 30)}
        {stepper('ignoreEnd', 'lbl_ign_end', 'И с конца, сек', 0, 7200, 30)}
      </div>
      <details><summary>{t('sum_delay', 'Тонкая настройка поиска')}</summary>
        <div><label className="gcard__label" htmlFor="delay">{t('lbl_delay', 'Задержка чата')}</label>
          <div className="slider-wrap">
            <span className="slider-bubble" id="delayBubble" style={{ left: `calc(${state.delay / 60 * 100}% + ${13 - state.delay / 60 * 26}px)` }}>{state.delay} {t('js_sec', 'с')}</span>
            <input id="delay" className="slider" type="range" min={0} max={60} step={1} value={state.delay}
              aria-describedby="delayHint" onChange={event => onChange({ delay: Number(event.currentTarget.value) })} />
            <div className="scale" aria-hidden="true"><span>0</span><span>30</span><span>60</span></div>
          </div>
          <p className="metric" id="delayHint">{t('hint_delay_full', 'Через сколько секунд после события зрители начинают писать в чат.')}</p>
        </div>
      </details>
    </fieldset>}

    <fieldset className="gcard sketchy" id="looksCard">
      <legend className="vh">{t('hdr_looks', 'Как это будет выглядеть')}</legend>
      <h3 className="gcard__t">{t('hdr_looks', 'Как это будет выглядеть')}</h3>
      <p className="gcard__label" id="resLabel">{t('lbl_resolution', 'Качество видео')}</p>
      <div className="segs" id="resOpts" role="radiogroup" aria-labelledby="resLabel">
        {(['480p', '720p', '1080p'] as const).map((value, i) => { const locked = parseInt(value, 10) > limits.maxHeight
          return <label className={`seg seg--${['fast', 'rec', 'pro'][i]}${locked ? ' is-locked' : ''}`} key={value}>
          <input type="radio" name="resolution" value={value} className="vh" checked={state.resolution === value}
            disabled={locked} onChange={() => selectLook('resolution', value)} />
          <span className="seg__box sketchy"><span className="seg__name">{value}</span>
            <span className="seg__meta">{t(['badge_res_480', 'badge_res_720', 'badge_res_1080'][i], ['Быстро', 'Оптимально', 'Исходник'][i])}</span>
            <span className="seg__more"><span className="seg__more-in"><span className="seg__more-txt">
              {t(['hint_res_480', 'hint_res_720', 'hint_res_1080'][i], ['Быстрый рендер и небольшой файл.', 'Оптимально для вертикальных площадок.', 'Исходное качество записи.'][i])}
            </span></span></span>
            {locked && <span className="seg__lock">{t('quota_res_locked', 'в платном тарифе')}</span>}
          </span>
        </label> })}
      </div>

      {scan && <div id="qualityGroup" className={presetExpanded || revealed && chosen('resolution') ? '' : 'hidden'}>
        <p className="gcard__label" id="qualityLabel">{t('lbl_cut_quality', 'Точность нарезки')}</p>
        <div className="segs" id="qualityOpts" role="radiogroup" aria-labelledby="qualityLabel">
          {(['standard', 'deep'] as const).map(value => <label className="seg seg--hinted" key={value}>
            <input type="radio" name="cutQuality" value={value} className="vh" checked={state.cutQuality === value}
              onChange={() => selectLook('cutQuality', value)} />
            <span className="seg__box sketchy"><span className="seg__name">{t(value === 'deep' ? 'opt_qdeep_n' : 'opt_qstd_n', value === 'deep' ? 'Высокая' : 'Обычная')}</span>
              <span className="seg__meta">{t(value === 'deep' ? 'opt_qdeep_h' : 'opt_qstd_h', value === 'deep' ? 'Дополнительный проход анализа.' : 'Быстрый анализ.')}</span></span>
          </label>)}
        </div>
      </div>}

      <div id="formatGroup" className={live || presetExpanded || revealed && chosen('resolution') && (!scan || chosen('cutQuality')) ? '' : 'hidden'}>
        <p className="gcard__label" id="vertLabel">{t('lbl_format', 'Формат видео')}</p>
        <div className="opts" id="vertOpts" role="radiogroup" aria-labelledby="vertLabel">
          {(['off', 'blur', 'crop', 'auto'] as const).map((value, i) => (live && value !== 'off' && value !== 'crop') ? null : <label className="opt" key={value}>
            <input type="radio" name="vertical" value={value} className="vh" checked={state.vertical === value}
              onChange={() => selectLook('vertical', value)} />
            <span className="opt__box sketchy"><span className="opt__name">{t(['opt_raw_n', 'opt_blur_n', 'opt_crop_n', 'opt_auto_n'][i], ['Как есть', 'Размытые поля', 'Обрезка по центру', 'Автоматически'][i])}</span>
              <span className="opt__hint">{t(['opt_raw_h', 'opt_blur_h', 'opt_crop_h', 'opt_auto_h'][i], ['16:9 — исходный кадр.', '9:16 — фон дорисован блюром.', '9:16 — края кадра обрезаны.', '9:16 — кадрирование по содержимому.'][i])}</span></span>
          </label>)}
        </div>
      </div>
      <label className="tgl" id="sourceCreditTgl">
        <input type="checkbox" id="sourceCredit" className="vh" checked={state.sourceCredit}
          onChange={event => onChange({ sourceCredit: event.currentTarget.checked })} />
        <span className="tgl__sw" aria-hidden="true" />
        <span className="tgl__txt">{t('tgl_credit_n', 'Указать автора')}<small id="sourceCreditHint">{t('tgl_credit_h', 'Добавить автора источника к клипу')}</small></span>
      </label>
      {!live && faceWarning && <p className="subs-warn" id="facesWarn" role="status">{faceWarning}</p>}
      {health.data?.asr === false && <div id="subsGroup">
        <p className="subs-note" id="subsNote">{t('note_subs_after', 'Субтитры настраиваются у каждого клипа после нарезки.')}</p>
        <p className="subs-warn" id="subsWarn" role="status">{t('js_asr_unavailable', 'Распознавание речи не установлено в этой сборке, поэтому субтитров не будет.')}</p>
      </div>}
    </fieldset>
  </>
}
