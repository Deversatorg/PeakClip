import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore,
  type CSSProperties, type FocusEvent, type PointerEvent as ReactPointerEvent } from 'react'
import { useI18n } from '../../useI18n'
import { clock } from '../../shared/format/clock'
import { chartGrid, chartMedian, chartPaths, chartY, clipWindows, momentLevels, momentSeconds,
  momentWindow, pinLanes, type Moment } from '../clips/peakChart'
import { peakChartStore, selectedMoment, type PeakChartStore } from '../clips/peakChartStore'

type Translate = (key: string, fallback: string) => string
type Vars = CSSProperties & Record<`--${string}`, string | number>

/* График пиков (этап 5, порция 5.4б; раньше его рисовал legacy.js в эти же
   узлы). Данные — peakChartStore, клип момента открывает порт карточек.
   Разметка, классы и id прежние: на них стоят стили и сценарий
   test_peak_chart_browser.cjs, записанный на старом коде. */

function readoutText(m: Moment, t: Translate): string {
  const bits = [`#${m.index}`, String(m.time)]
  if (m.span) bits.push(`${m.span} ${t('js_sec', 'с')}`)
  if (m.mode === 'sequential') {
    bits.push(t('hype_sequential', 'По порядку'))
  } else {
    // Процентиль и число отреагировавших различают моменты куда лучше, чем z.
    if (typeof m.percentile === 'number') {
      bits.push(`${t('js_stronger_than', 'сильнее')} ${Math.round(m.percentile * 100)}% ${t('js_of_record', 'записи')}`)
    }
    if (typeof m.reactors === 'number' && m.reactors > 0) {
      bits.push(`${Math.round(m.reactors)} ${t('js_reactors', 'в реакции')}`)
    }
  }
  if (m.chapter_title) bits.push(String(m.chapter_title))
  return bits.join(' · ')
}

/* Факт строки подробностей: шаблон из словаря с {n}, число в нём выделено.
   Порядок слов в языках разный («клип 45 с» / «45 s clip»). */
function Fact({ template, value, className = 'peakchart__fact' }: { template: string; value: string; className?: string }) {
  const parts = String(template).split('{n}')
  return <span className={className}>{parts.map((part, i) => <Fragment key={i}>
    {part}{i < parts.length - 1 && <b>{value}</b>}
  </Fragment>)}</span>
}

function Readout({ m, t }: { m: Moment; t: Translate }) {
  return <>
    <span className="peakchart__badge">{String(m.index)}</span>
    <span className="peakchart__time">{String(m.time)}</span>
    <span className="peakchart__facts">
      {!!m.span && <Fact template={t('peaks_fact_clip', 'клип {n}')} value={`${m.span} ${t('js_sec', 'с')}`} />}
      {m.mode === 'sequential'
        ? <Fact template={t('hype_sequential', 'По порядку')} value="" />
        : <>
          {typeof m.percentile === 'number' && <Fact template={t('peaks_fact_stronger', 'сильнее {n} записи')}
            value={`${Math.round(m.percentile * 100)}%`} />}
          {typeof m.reactors === 'number' && m.reactors > 0 && <Fact template={t('peaks_fact_reactors', '{n} в реакции')}
            value={String(Math.round(m.reactors))} />}
        </>}
      {/* Название главы — данные извне (YouTube), поэтому только текстом. */}
      {!!m.chapter_title && <span className="peakchart__fact peakchart__fact--chapter"
        title={String(m.chapter_title)}>{String(m.chapter_title)}</span>}
    </span>
  </>
}

const HEAD = {
  chat: { title: ['peaks_title_chat', 'Активность чата по ходу записи'],
    lede: ['peaks_lede_chat', 'Чем выше кривая, тем сильнее чат реагировал на происходящее.'] },
  replays: { title: ['peaks_title_replays', 'Повторные просмотры по ходу записи'],
    lede: ['peaks_lede_replays', 'Чем выше кривая, тем чаще зрители пересматривали это место.'] },
  plain: { title: ['peaks_title_plain', 'Найденные моменты'],
    lede: ['peaks_lede_plain', 'Чем выше отметка, тем сильнее момент среди найденных.'] },
} as const

export function PeaksIsland({ store = peakChartStore }: { store?: PeakChartStore }) {
  const { t } = useI18n()
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot)
  const { moments, signal } = state
  const [open, setOpen] = useState(false)
  // Момент в строке подробностей: наведённый или в фокусе; null — выбранный.
  const [hover, setHover] = useState<number | null>(null)
  const [cursor, setCursor] = useState<{ ratio: number; value: number } | null>(null)
  const [lanes, setLanes] = useState<{ lanes: number[]; count: number } | null>(null)
  const railRef = useRef<HTMLDivElement>(null)
  const trackRef = useRef<HTMLDivElement>(null)

  // Новый прогон (полка закрывается) и новые моменты (показ — снова выбранный).
  useEffect(() => { if (!moments) setOpen(false) }, [moments])
  useEffect(() => { setHover(null) }, [moments])

  const chart = useMemo(() => {
    if (!moments) return null
    // Длину записи предпочитаем ту, что пришла с кривой: отметки обязаны лежать в её шкале.
    const lastAt = moments.reduce((max, m) => Math.max(max, momentSeconds(m)), 0)
    const total = (signal && signal.duration) || (state.vodDuration > lastAt ? state.vodDuration : 0)
      || lastAt * 1.04 || 1
    const values = signal && signal.values
    const paths = chartPaths(values)
    // Порядок слоёв снизу вверх: сетка и обычный уровень, заливка, её яркий
    // дубль в окнах клипов, линия и её яркий дубль.
    const plot = paths
      ? clipWindows(moments, total) + chartGrid(chartMedian(values)) + `
      <path class="peakchart__area" d="${paths.area}"/>
      <path class="peakchart__area peakchart__area--clip" d="${paths.area}" clip-path="url(#peakClipWin)"/>
      <path class="peakchart__line" d="${paths.line}" vector-effect="non-scaling-stroke"/>
      <path class="peakchart__line peakchart__line--clip" d="${paths.line}"
        clip-path="url(#peakClipWin)" vector-effect="non-scaling-stroke"/>`
      : chartGrid(0)
    // Без кривой точка садится на высоту по относительной силе.
    const levels = momentLevels(moments)
    const signalAt = (seconds: number) => {
      const i = Math.round((seconds / total) * (values!.length - 1))
      return values![Math.max(0, Math.min(values!.length - 1, i))]
    }
    const pins = moments.map((m, i) => {
      const f = Math.min(1, Math.max(0, momentSeconds(m) / total))
      return { m, f, value: paths ? signalAt(momentSeconds(m)) : levels[i] }
    })
    return { total, plot, curve: !!paths, pins, values: values || null }
  }, [moments, signal, state.vodDuration])

  const selected = selectedMoment(state)
  const shown = hover ?? selected
  const shownMoment = moments?.[shown] ?? null

  /* Раскладка номеров — в пикселях, поэтому заново при смене ширины. У
     закрытой полки ширины нет, и раскладка ждёт её открытия. */
  useLayoutEffect(() => {
    const track = trackRef.current
    if (!open || !track || !chart) return
    const layout = () => {
      const width = track.clientWidth
      if (width) setLanes(pinLanes(chart.pins.map(pin => pin.f * width)))
    }
    layout()
    if (typeof ResizeObserver === 'undefined') return
    let seen = Math.round(track.clientWidth)
    const observer = new ResizeObserver(entries => {
      const width = Math.round(entries[0]!.contentRect.width)
      if (width && width !== seen) { seen = width; layout() }
    })
    observer.observe(track)
    return () => observer.disconnect()
  }, [open, chart])

  if (!chart) {
    return <div className="reveal" id="statusReveal">
      <button type="button" className="reveal__tab hidden" id="tabPeaks" aria-expanded="false" aria-controls="panePeaks">
        <span className="reveal__tab-name">{t('summary_peaks', 'График вовлечённости')}</span>
        <span className="reveal__tab-count" id="momentsCount" aria-hidden="true" />
      </button>
    </div>
  }

  const kind = !chart.curve ? 'plain' : state.source === 'youtube' ? 'replays' : 'chat'
  const head = HEAD[kind]
  const spot = shownMoment && chart.total > 0 ? momentWindow(shownMoment, chart.total) : null
  const hideCursor = () => setCursor(null)

  const onRailMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const target = e.target as Element
    // Над номером показываем сам момент; вне рамки перекрестию делать нечего.
    if (!chart.curve || !target.closest('#momentsFrame') || target.closest('.peakpin')) { hideCursor(); return }
    const box = trackRef.current?.getBoundingClientRect()
    if (!box || !box.width || !chart.values) return
    const ratio = Math.max(0, Math.min(1, (e.clientX - box.left) / box.width))
    setCursor({ ratio, value: Number(chart.values[Math.round(ratio * (chart.values.length - 1))]) })
    // Указатель ушёл с номера на кривую — подробности возвращаются к выбранному.
    if (hover !== null && hover !== selected) setHover(null)
  }
  const onRailLeave = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.target !== railRef.current) return
    hideCursor(); setHover(null)
  }
  const onRailBlur = (e: FocusEvent<HTMLDivElement>) => {
    if (e.relatedTarget && railRef.current?.contains(e.relatedTarget as Node)) return
    hideCursor(); setHover(null)
  }
  const showPin = (i: number) => { hideCursor(); setHover(i) }

  return <div className="reveal" id="statusReveal">
    {/* Своя вкладка: клик и состояние раскрытия принадлежат PeaksIsland. */}
    <button type="button" className="reveal__tab" id="tabPeaks" aria-expanded={open} aria-controls="panePeaks"
      onClick={event => { event.stopPropagation(); setOpen(value => !value); setHover(null) }}>
      <span className="reveal__tab-name">{t('summary_peaks', 'График вовлечённости')}</span>
      <span className="reveal__tab-count" id="momentsCount" aria-hidden="true">{String(chart.pins.length)}</span>
    </button>
    <div className={`reveal__pane${open ? '' : ' hidden'}`} id="panePeaks" role="region" aria-labelledby="tabPeaks">
      <div className={`peakchart${chart.curve ? ' has-curve' : ''}`} id="momentsRail" ref={railRef}
        onPointerMove={onRailMove} onPointerLeave={onRailLeave} onBlur={onRailBlur}>
        <div className="peakchart__head">
          <div className="peakchart__intro">
            <p className="peakchart__title" id="momentsTitle">{t(head.title[0], head.title[1])}</p>
            <p className="peakchart__lede" id="momentsLede">{`${t(head.lede[0], head.lede[1])} ${t('peaks_lede_pins',
              'Номерами отмечены моменты, из которых сделаны клипы, по убыванию силы. Нажмите на номер, чтобы открыть клип.')}`}</p>
          </div>
          <ul className="peakchart__legend">
            <li><i className="peakchart__key peakchart__key--curve" aria-hidden="true" /><span id="momentsKeyCurve">
              {state.source === 'youtube' ? t('peaks_key_replays', 'Повторы') : t('peaks_key_chat', 'Активность чата')}</span></li>
            <li><i className="peakchart__key peakchart__key--clip" aria-hidden="true" /><span>{t('peaks_key_clip', 'Отрезок клипа')}</span></li>
            <li><i className="peakchart__key peakchart__key--typical" aria-hidden="true" /><span>{t('peaks_key_typical', 'Обычный уровень')}</span></li>
          </ul>
        </div>
        <div className="peakchart__frame" id="momentsFrame" style={{ '--lanes': lanes?.count ?? 1 } as Vars}>
          <div className={`peakchart__spot${spot ? ' is-on' : ''}`} id="momentsSpot" aria-hidden="true"
            style={spot ? { '--f': ((spot.x + spot.w / 2) / 1000).toFixed(4), '--w': (spot.w / 1000).toFixed(4) } as Vars : undefined} />
          <svg className="peakchart__svg" viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true" focusable="false">
            <defs>
              <linearGradient id="peakFill" x1="0" y1="0" x2="0" y2="1"><stop className="peakchart__stop-a" offset="0%" /><stop className="peakchart__stop-b" offset="100%" /></linearGradient>
              <linearGradient id="peakFillClip" x1="0" y1="0" x2="0" y2="1"><stop className="peakchart__stop-clip-a" offset="0%" /><stop className="peakchart__stop-clip-b" offset="100%" /></linearGradient>
            </defs>
            {/* Разметка слоёв — строкой из чисел (peakChart.ts), без текста людей. */}
            <g id="momentsPlot" dangerouslySetInnerHTML={{ __html: chart.plot }} />
          </svg>
          <div className="peakchart__pins" id="momentsTrack" ref={trackRef}>
            {chart.pins.map(({ m, f, value }, i) => <button type="button" key={`${i}:${m.index}:${momentSeconds(m)}`}
              className={`peakpin${m.index === 1 ? ' peakpin--top' : ''}${i === shown ? ' is-on' : ''}`}
              style={{ '--at': `${(f * 100).toFixed(3)}%`, '--f': f.toFixed(4), '--yf': (chartY(value) / 100).toFixed(4),
                ...(lanes ? { '--lane': lanes.lanes[i] ?? 0 } : {}) } as Vars}
              data-moment={i} data-f={f.toFixed(4)}
              aria-label={`${t('js_rank', 'Место')} ${m.index}, ${m.time}. ${readoutText(m, t)}`}
              onPointerOver={() => showPin(i)} onFocus={() => showPin(i)}
              onClick={() => { store.pin(i); setHover(i); store.openClip(i) }}>
              <span className="peakpin__badge" aria-hidden="true">{String(m.index)}</span>
              <i className="peakpin__stem" aria-hidden="true" /><i className="peakpin__dot" aria-hidden="true" />
            </button>)}
          </div>
          <div className={`peakchart__cursor${cursor && cursor.ratio > 0.78 ? ' is-flip' : ''}`} id="momentsCursor"
            hidden={!cursor} aria-hidden="true"
            style={cursor ? { '--f': cursor.ratio.toFixed(4), '--yf': (chartY(cursor.value) / 100).toFixed(4) } as Vars : undefined}>
            <span className="peakchart__tag">
              <span className="peakchart__tag-time" id="momentsCursorTime">{cursor && chart.total ? clock(cursor.ratio * chart.total) : ''}</span>
              <span className="peakchart__tag-level" id="momentsCursorLevel">{cursor
                ? t('peaks_cursor_level', '{n} от пика').replace('{n}', `${Math.round(cursor.value * 100)}%`) : ''}</span>
            </span>
          </div>
        </div>
        {/* Ось: начало, четверти, конец — те же точки, что вертикали сетки. */}
        <div className="peakchart__axis" id="momentsAxis" aria-hidden="true">
          {[0, 0.25, 0.5, 0.75, 1].map((f, i) => <span key={f}
            className={`peakchart__tick${i === 0 ? ' peakchart__tick--start' : i === 4 ? ' peakchart__tick--end' : ''}${i % 2 ? ' peakchart__tick--q' : ''}`}
            style={{ '--f': f } as Vars}>{clock(chart.total * f)}</span>)}
        </div>
        <div className="peakchart__detail">
          <div className="peakchart__nav">
            <button type="button" className="peakchart__step" id="momentsPrev" data-step="-1" aria-label={t('peaks_prev', 'Предыдущий момент')}
              disabled={selected <= 0} onClick={() => { store.step(-1); setHover(null) }}>‹</button>
            <button type="button" className="peakchart__step" id="momentsNext" data-step="1" aria-label={t('peaks_next', 'Следующий момент')}
              disabled={selected >= chart.pins.length - 1} onClick={() => { store.step(1); setHover(null) }}>›</button>
          </div>
          <output className="peakchart__readout" id="momentsReadout" aria-live="polite">
            {shownMoment && <Readout m={shownMoment} t={t} />}
          </output>
          <button type="button" className="peakchart__open" id="momentsOpen" hidden={!store.hasClip(shown)}
            onClick={() => store.openClip(shown)}>{t('peaks_open', 'Открыть клип')}</button>
        </div>
      </div>
    </div>
  </div>
}
