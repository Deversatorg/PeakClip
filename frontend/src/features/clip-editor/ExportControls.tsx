import { useEffect, useRef } from 'react'
import { useI18n } from '../../useI18n'

export interface ExportControlsProps {
  href: string
  filename: string
  fmt: string
  hasUnbaked: boolean
  decorNote: string
  busy: boolean
  batchBusy: boolean
  otherUnbakedCount: number
  open: boolean
  onOpenChange: (open: boolean) => void
  onPrimary: () => void
  onBurn: () => void
  onBurnAll: () => void
  onSource: () => void
}

export default function ExportControls({
  href, filename, fmt, hasUnbaked, decorNote, busy, batchBusy,
  otherUnbakedCount, open, onOpenChange, onPrimary, onBurn, onBurnAll, onSource,
}: ExportControlsProps) {
  const { t } = useI18n()
  const rootRef = useRef<HTMLDivElement>(null)
  const moreRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const first = menuRef.current?.querySelector<HTMLButtonElement>('.clip__dl-item:not(:disabled)')
    first?.focus()
  }, [open])

  useEffect(() => {
    if (!open) return
    const onOutside = (event: Event) => {
      if (event.target instanceof Node && !rootRef.current?.contains(event.target)) onOpenChange(false)
    }
    document.addEventListener('pointerdown', onOutside)
    document.addEventListener('click', onOutside)
    return () => {
      document.removeEventListener('pointerdown', onOutside)
      document.removeEventListener('click', onOutside)
    }
  }, [open, onOpenChange])

  const menuItem = (action: string, label: string, hint: string, callback: () => void, disabled = false) => (
    <button key={action} type="button" role="menuitem" className="clip__dl-item"
      data-dl-act={action} disabled={disabled} onClick={() => {
        if (disabled) return
        onOpenChange(false)
        callback()
      }}>
      <span className="clip__dl-item-name">{label}</span>
      {hint && <span className="clip__dl-item-hint">{hint}</span>}
    </button>
  )

  const onMenuKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(menuRef.current?.querySelectorAll<HTMLButtonElement>('.clip__dl-item:not(:disabled)') || [])
    const at = items.indexOf(document.activeElement as HTMLButtonElement)
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      onOpenChange(false)
      moreRef.current?.focus()
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      if (items.length) items[(at + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus()
    } else if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault()
      if (items.length) items[event.key === 'Home' ? 0 : items.length - 1]?.focus()
    }
  }

  const moreLabel = t('js_dl_more', 'Ещё: вшить без скачивания, исходник')
  const burnAllHint = otherUnbakedCount
    ? t('js_dl_burn_all_hint', 'Не вшито в {n} — у каждого своё оформление').replace('{n}', String(otherUnbakedCount))
    : t('js_dl_burn_all_none', 'Во всех клипах всё вшито')

  return <div className="clip__cta" ref={rootRef}>
    <div className="clip__dl">
      <a className={`btn btn--sm clip__download${hasUnbaked ? ' is-burn' : ''}${busy ? ' is-busy' : ''}`}
        href={href} data-fmt={fmt} download={filename} aria-disabled={busy ? 'true' : undefined}
        onClick={(event) => { event.preventDefault(); event.stopPropagation(); if (!busy) onPrimary() }}>
        <span className="clip__dl-label">{busy ? t('js_burning', 'Вшиваю…')
          : `${t(hasUnbaked ? 'js_dl_burn' : 'js_dl_169', hasUnbaked ? 'Вшить и скачать' : 'Скачать')} ${fmt}`}</span>
      </a>
      <button ref={moreRef} type="button" className="clip__dl-more" aria-haspopup="menu"
        aria-expanded={open} aria-label={moreLabel} title={moreLabel}
        disabled={busy || batchBusy} onClick={(event) => {
          event.preventDefault()
          onOpenChange(!open)
        }}>
        <svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.5L6 8l3.5-3.5" /></svg>
      </button>
      {open && <div ref={menuRef} className="clip__dl-menu" role="menu" aria-label={moreLabel} onKeyDown={onMenuKeyDown}>
        {hasUnbaked && menuItem('burn', t('js_dl_only_burn', 'Только вшить'),
          t('js_dl_only_burn_hint', 'Записать в файл, не скачивая'), onBurn)}
        {menuItem('burn-all', t('js_dl_burn_all', 'Вшить во все клипы'), burnAllHint, onBurnAll, otherUnbakedCount === 0)}
        <i className="clip__dl-sep" role="separator" />
        {menuItem('source', t('js_dl_source', 'Скачать исходник'),
          t('js_dl_source_hint', 'Без субтитров, заголовка, музыки и вставки'), onSource)}
      </div>}
    </div>
    <p className="clip__dl-note" hidden={!hasUnbaked}>{hasUnbaked ? decorNote : ''}</p>
  </div>
}
