import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { clipFileLinksStore } from './clipFileLinksStore'

/** @param {{
 *   description?: string,
 *   rows?: Array<{label: string, value: string}>,
 *   files?: Array<{url: string, label: string, kind?: 'wide' | 'subtitle'}>,
 *   domKey?: string,
 *   labels: {description: string, copy: string, copied: string, select: string, details: string, moreFiles: string},
 *   onCopy: (text: string) => Promise<boolean>,
 * }} props */
export default function ClipExtras({
  domKey = '',
  description,
  rows = [],
  files = [],
  labels,
  onCopy,
}) {
  const subscribe = useCallback(listener => clipFileLinksStore.subscribe(domKey, listener), [domKey])
  const snapshot = useCallback(() => clipFileLinksStore.getSnapshot(domKey), [domKey])
  const links = useSyncExternalStore(subscribe, snapshot, snapshot)
  const outputRef = useRef(null)
  const timerRef = useRef(null)
  const mountedRef = useRef(true)
  const [copyStatus, setCopyStatus] = useState(null)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      window.clearTimeout(timerRef.current)
    }
  }, [])

  if (!description && !rows.length && !files.length) return null

  async function copyDescription() {
    const copied = await onCopy(description)
    if (!mountedRef.current) return
    if (!copied && outputRef.current) {
      const selection = window.getSelection()
      const range = document.createRange()
      range.selectNodeContents(outputRef.current)
      selection?.removeAllRanges()
      selection?.addRange(range)
    }
    setCopyStatus(copied ? 'copied' : 'select')
    window.clearTimeout(timerRef.current)
    timerRef.current = window.setTimeout(() => setCopyStatus(null), 1800)
  }

  return <>
    {description ? <div className="clip__desc">
      <span className="clip__desc-label">{labels.description}</span>
      <span className="clip__desc-row">
        <output ref={outputRef} className="clip__desc-text">{description}</output>
        <button type="button" className="clip__desc-copy" onClick={copyDescription}>
          {copyStatus ? labels[copyStatus] : labels.copy}
        </button>
      </span>
    </div> : null}
    {rows.length ? <details className="disclosure clip__details">
      <summary>{labels.details}</summary>
      <dl className="clip__details-list">
        {rows.map(({ label, value }, index) => <div key={`${label}-${index}`}>
          <dt>{label}</dt><dd>{value}</dd>
        </div>)}
      </dl>
    </details> : null}
    {files.length ? <div className="clip__files dev-only">
      {labels.moreFiles}:{' '}{files.map(({ url, label, kind }, index) => <a
        href={(domKey && kind === 'wide' ? links.wideUrl : domKey && kind === 'subtitle' ? links.subtitleUrl : '') || url}
        download key={`${kind || url}-${index}`}>{label}</a>)}
    </div> : null}
  </>
}
