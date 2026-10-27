import { Fragment, useRef } from 'react'
import { useI18n } from '../../useI18n'

const TAB_GLYPHS = {
  title: 'Aa',
  subs: 'ab',
  color: null,
  frame: ['frame'],
  music: ['music', 'music', 'music', 'music'],
  footage: ['footage', 'footage'],
}

function parseStyle(style) {
  if (!style || typeof style !== 'string') return undefined
  const result = {}
  for (const declaration of style.split(';')) {
    const separator = declaration.indexOf(':')
    if (separator < 1) continue
    const property = declaration.slice(0, separator).trim()
    const value = declaration.slice(separator + 1).trim()
    if (!property || !value) continue
    const name = property.startsWith('--')
      ? property
      : property.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())
    result[name] = value
  }
  return result
}

function TabGlyph({ id }) {
  const glyph = TAB_GLYPHS[id]
  if (glyph === null) return null
  if (typeof glyph === 'string') return glyph
  return glyph?.map((type, index) => <i key={`${type}-${index}`} />)
}

function ClearIcon() {
  return <svg className="clip__tab-x-ico" viewBox="0 0 12 12" aria-hidden="true">
    <path d="M2 2l8 8M10 2l-8 8" />
  </svg>
}

/** @typedef {{id: string, labelKey: string, label: string, summary: {value?: string, style?: string, on?: boolean}, clearLabel?: string|null}} ClipTab */

/**
 * @param {{domKey: string, tabs: ClipTab[], active: string|null, onSelect: (id: string)=>void, onClear: (id: string, button: HTMLButtonElement)=>void}} props
 */
export default function ClipTabs({ domKey, tabs, active, onSelect, onClear }) {
  const { t } = useI18n()
  const buttons = useRef([])
  const labelId = `cliptabs-${domKey}`

  const handleKeyDown = (event, index) => {
    let nextIndex
    if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabs.length
    else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length
    else if (event.key === 'Home') nextIndex = 0
    else if (event.key === 'End') nextIndex = tabs.length - 1
    else return
    event.preventDefault()
    buttons.current[nextIndex]?.focus()
  }

  return <>
    <p className="clip__tabs-label" id={labelId}>{t('js_tabs_label', 'Настроить клип')}</p>
    <div className="clip__tabs" role="group" aria-labelledby={labelId}>
      {tabs.map((tab, index) => {
        const { id, summary = {} } = tab
        const hasClear = Boolean(tab.clearLabel)
        const on = Boolean(summary.on)
        const classes = [
          'clip__tab', `clip__tab--${id}`,
          on && 'is-on', hasClear && on && 'has-x',
        ].filter(Boolean).join(' ')
        const previewStyle = parseStyle(summary.style)
        const content = <>
          <button type="button" className={classes} id={`cliptab-${domKey}-${id}`} data-tab={id}
            aria-controls={`clippanel-${domKey}-${id}`} aria-expanded={String(id === active)}
            ref={element => { buttons.current[index] = element }}
            onClick={() => onSelect(id)} onKeyDown={event => handleKeyDown(event, index)}>
            <span className={`clip__tab-pv clip__tab-pv--${id}`} style={previewStyle} aria-hidden="true">
              <TabGlyph id={id} />
            </span>
            <span className="clip__tab-txt">
              <span className="clip__tab-name">{t(tab.labelKey, tab.label)}</span>
              <span className="clip__tab-val">{summary.value}</span>
            </span>
            {hasClear && <i className="clip__tab-xslot" aria-hidden="true" />}
            <i className="clip__tab-chev" aria-hidden="true" />
          </button>
          {hasClear && <button type="button" className="clip__tab-x" aria-label={tab.clearLabel}
            title={tab.clearLabel} data-tab-clear={id} hidden={!on}
            onClick={event => onClear(id, event.currentTarget)}>
            <ClearIcon />
          </button>}
        </>
        return hasClear
          ? <div className="clip__tabcell" key={id}>{content}</div>
          : <Fragment key={id}>{content}</Fragment>
      })}
    </div>
  </>
}
