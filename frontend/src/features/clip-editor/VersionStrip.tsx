import { useId } from 'react'
import { useI18n } from '../../useI18n'

export interface ClipVersion {
  id?: string | number
  version_id?: string | number
  n?: number | string
  kind?: string
  created_at?: string | null
  active?: boolean
  music?: unknown
  footage?: unknown
  mode?: string
  title_off?: boolean
}

export interface VersionStripProps {
  domKey?: string
  versions: readonly ClipVersion[]
  activeVersion?: string | number | null
  busy?: boolean
  status?: string | null
  error?: string | null
  onSwitch: (versionId: string | number) => void
  labelId?: string
}

const LAYERS = [
  ['music', 'js_ver_music', 'музыка'],
  ['footage', 'js_ver_footage', 'вставка'],
  ['frame', 'js_ver_frame', 'кадр'],
  ['title', 'js_ver_title', 'заголовок'],
] as const

const FRAMING_MODES: Record<string, [string, string]> = {
  auto: ['js_framing_mode_auto', 'Автоматически'], smart: ['js_framing_mode_smart', 'Следить за действием'],
  asd: ['js_framing_mode_asd', 'По говорящему'], blur: ['js_framing_mode_blur', 'Полный кадр с размытием'],
  layout: ['js_framing_mode_layout', 'Вебка + экран'], manual: ['js_framing_mode_manual', 'Ручная рамка'],
}

function VersionIcon({ name }: { name: 'music' | 'footage' | 'frame' | 'title' | 'off' }) {
  if (name === 'music') return <svg viewBox="0 0 10 10"><path d="M1 9V6" strokeWidth="1.6" style={{ stroke: 'var(--azure)' }} /><path d="M3.7 9V3" strokeWidth="1.6" style={{ stroke: 'var(--acid)' }} /><path d="M6.3 9V1" strokeWidth="1.6" style={{ stroke: 'var(--flare)' }} /><path d="M9 9V5" strokeWidth="1.6" style={{ stroke: 'var(--punch)' }} /></svg>
  if (name === 'footage') return <svg viewBox="0 0 10 11"><rect x="1.5" y="1" width="7" height="4" fill="none" strokeWidth="1.2" style={{ stroke: 'var(--paper-500, #c9c6bf)' }} /><rect x="1.5" y="6.5" width="7" height="3.5" style={{ fill: 'var(--acid)' }} /></svg>
  if (name === 'frame') return <svg viewBox="0 0 9 12"><rect x="1" y="1" width="7" height="10" fill="none" strokeWidth="1.2" strokeDasharray="2 1.4" style={{ stroke: 'var(--punch)' }} /></svg>
  return <b className={name === 'off' ? 'is-struck' : undefined}>Aa</b>
}

function versionTime(version: ClipVersion) {
  const when = version.created_at ? new Date(version.created_at) : null
  if (!when || Number.isNaN(when.getTime())) return { short: '', full: '' }
  const pad = (value: number) => String(value).padStart(2, '0')
  const today = new Date().toDateString() === when.toDateString()
  return {
    short: today ? `${pad(when.getHours())}:${pad(when.getMinutes())}` : `${pad(when.getDate())}.${pad(when.getMonth() + 1)}`,
    full: when.toLocaleString(undefined, { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }),
  }
}

export default function VersionStrip({ domKey, versions, activeVersion, busy = false, status, error, onSwitch, labelId }: VersionStripProps) {
  const { t } = useI18n()
  const generatedId = useId()
  const resolvedLabelId = labelId || (domKey ? `clipvers-${domKey}` : `clipvers-${generatedId}`)
  const visible = versions.length > 1

  return <div className="clip__vers" hidden={!visible}>
    <span className="clip__vers-label" id={resolvedLabelId}>{t('js_versions', 'Версии')}</span>
    <div className="clip__vers-list" role="group" aria-labelledby={resolvedLabelId}>
      {visible && versions.map((version, index) => {
        const id = version.version_id ?? version.id
        if (id == null) return null
        const active = id === activeVersion
        const original = version.kind === 'original'
        const n = Math.max(1, Number(version.n) || Number(String(id).replace(/^v/, '')) || 2) - 1
        const number = original ? t('js_ver_original', 'Исходник') : String(n).padStart(2, '0')
        const name = original ? t('js_ver_original', 'Исходник') : `${t('js_ver_n', 'Версия')} ${n}`
        const time = versionTime(version)
        const details: string[] = []
        if (original) details.push(t('js_ver_none', 'без правок'))
        else {
          if (version.music) details.push(t('js_ver_music', 'музыка'))
          if (version.footage) details.push(t('js_ver_footage', 'вставка'))
          if (version.kind === 'framing') {
            const mode = FRAMING_MODES[version.mode || 'auto']
            details.push(`${t('js_ver_frame', 'кадр')}: ${mode ? t(mode[0], mode[1]) : version.mode || t('js_framing_mode_auto', 'Автоматически')}`)
          }
          if (version.kind === 'burn') details.push(version.title_off ? t('js_ver_title_off', 'без заголовка') : t('js_ver_title', 'заголовок'))
        }
        const hint = [name, time.full].filter(Boolean).join(' · ') + ' — ' + details.join(', ')
        const layers = LAYERS.filter(([key]) => key === 'music' ? Boolean(version.music)
          : key === 'footage' ? Boolean(version.footage)
            : key === 'frame' ? version.kind === 'framing'
              : version.kind === 'burn' && !version.title_off)
        const emptyLabel = original ? t('js_ver_none', 'без правок') : t('js_ver_burn', 'прожиг')
        return <button key={id ?? index} type="button"
          className={`clip__ver${active ? ' is-active' : ''}${original ? ' is-original' : ''}`}
          data-version-id={id} aria-pressed={active} title={hint} aria-label={hint}
          disabled={busy} onClick={() => { if (!active) onSwitch(String(id)) }}>
          <span className="clip__ver-top" aria-hidden="true"><span className="clip__ver-n">{number}</span><span className="clip__ver-t">{time.short}</span></span>
          <span className="clip__ver-what" aria-hidden="true">
            {layers.map(([key, labelKey, fallback]) => <span key={key} className={`clip__ver-tag is-${key}`}><i><VersionIcon name={key} /></i>{t(labelKey, fallback)}</span>)}
            {version.kind === 'burn' && version.title_off && <span className="clip__ver-tag is-off"><i><VersionIcon name="off" /></i>{t('js_ver_title_off', 'без заголовка')}</span>}
            {!layers.length && !(version.kind === 'burn' && version.title_off) && <span className="clip__ver-tag is-none">{emptyLabel}</span>}
          </span>
        </button>
      })}
    </div>
    <span className={`clip__vers-status${busy ? ' is-busy' : ''}${error ? ' is-error' : ''}${!busy && !error && status ? ' is-success' : ''}`} aria-live="polite" role={error ? 'alert' : undefined}>{busy ? <span className="vh">{status || t('js_ver_switching', 'Переключаю…')}</span> : error || status || ''}</span>
  </div>
}
