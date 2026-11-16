import { useEffect, useState } from 'react'

const SWAP_ICON = (
  <svg width="16" height="16" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
    <path d="M4 7.5h10.5M12 4.5l3 3-3 3M16 12.5H5.5M8 9.5l-3 3 3 3" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
)

const TRASH_ICON = (
  <svg width="16" height="16" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
    <path d="M3.5 5.5h13M8 5.5V3.8h4v1.7M5.2 5.5l.9 11h7.8l.9-11M8.4 8.5v5.5M11.6 8.5v5.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
)

/** Renders the contents of a clip tile; the host owns the outer .cliptile element. */
export default function ClipTile({
  hero, vertical, mainUrl, fileId, rank, title, eventTime, duration,
  secondsLabel, sourceName, marks = /** @type {Array<{text: string, kind?: string, title?: string}>} */ ([]),
  openLabel, replaceLabel, deleteLabel,
  replaceTitle, deleteTitle, actionsDisabled = false,
  onReplace = /** @type {(() => void) | undefined} */ (undefined),
  onDelete = /** @type {(() => void) | undefined} */ (undefined),
}) {
  const [video, setVideo] = useState(/** @type {HTMLVideoElement | null} */ (null))
  useEffect(() => {
    if (!video || video.preload !== 'none') return undefined
    const load = () => {
      if (video.preload !== 'none') return
      video.preload = 'metadata'
      video.load()
    }
    if (!('IntersectionObserver' in window)) { load(); return undefined }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) { load(); observer.disconnect() }
    }, { rootMargin: '200px' })
    observer.observe(video)
    return () => observer.disconnect()
  }, [video])
  return <>
    <button type="button" className="cliptile__open" aria-label={openLabel}>
      <span className={`cliptile__frame cliptile__frame--${vertical ? 'v' : 'h'}`}>
        <video ref={setVideo} className="cliptile__still" preload="none" muted playsInline data-file-id={fileId} tabIndex={-1} src={mainUrl} />
      </span>
      <span className={`cliptile__rank${hero ? ' cliptile__rank--top' : ''}`} aria-hidden="true">{rank}</span>
      <span className="cliptile__body">
        <span className="cliptile__name">{title}</span>
        <span className="cliptile__meta" aria-hidden="true">
          <span>{eventTime}</span>
          <span>{duration} {secondsLabel}</span>
          {sourceName ? <span className="cliptile__src">{sourceName}</span> : null}
        </span>
        {marks.map((mark, index) => <span
          key={`${index}-${mark.text}`}
          className={`cliptile__mark${mark.kind ? ` cliptile__mark--${mark.kind}` : ''}`}
          title={mark.title}
        >{mark.text}</span>)}
      </span>
    </button>
    <div className="cliptile__actions">
      <button type="button" className="cliptile__act cliptile__act--replace" aria-label={replaceLabel} title={replaceTitle}
        disabled={actionsDisabled} onClick={onReplace}>
        {SWAP_ICON}
      </button>
      <button type="button" className="cliptile__act cliptile__act--delete" aria-label={deleteLabel} title={deleteTitle}
        disabled={actionsDisabled} onClick={onDelete}>
        {TRASH_ICON}
      </button>
    </div>
  </>
}
