import { useEffect, useRef, useState } from 'react'
import { useI18n } from '../../useI18n'
import { workRefusalMessage } from '../../shared/workRefusal'

const FILE_ACCEPT = 'video/mp4,video/quicktime,video/webm,video/x-matroska,image/jpeg,image/png,image/webp,.mp4,.mov,.webm,.mkv,.m4v,.jpg,.jpeg,.png,.webp'
let accountEpoch = 0
if (typeof window !== 'undefined') window.addEventListener('peakclip:account', () => { accountEpoch += 1 })

/** @param {{domKey: string, visible?: boolean, linksAllowed?: boolean, uploadMb?: number, ownLimit?: number, ownRetentionDays?: number, expanded?: boolean, pageSignal?: AbortSignal, onExpandedChange?: (expanded: boolean) => void, status?: {text?: string, kind?: string} | null, onStatus?: (text: string, kind: string) => void, onAdded?: (item: any) => Promise<void> | void}} props */
export default function FootageUpload({
  domKey, visible = true, linksAllowed = false, uploadMb = 500, ownLimit = 30, ownRetentionDays = 10, expanded = false,
  pageSignal, onExpandedChange, status, onStatus, onAdded,
}) {
  const { t } = useI18n()
  const [url, setUrl] = useState('')
  const [linkLoading, setLinkLoading] = useState(false)
  const alive = useRef(true)
  const xhrRef = useRef(null)

  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  const report = (text, kind) => {
    if (!pageSignal?.aborted) onStatus?.(text, kind)
  }
  const fail = detail => report(workRefusalMessage(detail, t, t('js_foot_add_err', 'Не удалось добавить файл.')), 'error')

  function upload(file, input) {
    const requestEpoch = accountEpoch
    // Clear immediately so choosing the same file again still emits change.
    if (input) input.value = ''
    const limit = Number(uploadMb) || 500
    if (file.size > limit * 1024 * 1024) {
      report(t('js_foot_too_big', 'Файл больше {n} МБ.').replace('{n}', limit), 'error')
      return
    }

    const xhr = new XMLHttpRequest()
    xhrRef.current?.abort()
    xhrRef.current = xhr
    xhr.open('POST', '/api/footage/upload')
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    xhr.setRequestHeader('X-Footage-Name', encodeURIComponent(file.name))
    xhr.upload.onprogress = event => {
      if (requestEpoch !== accountEpoch || xhrRef.current !== xhr || !event.lengthComputable) return
      report(t('js_foot_uploading', 'Загружаю: {n}%').replace('{n}', Math.round(event.loaded / event.total * 100)), 'busy')
    }
    xhr.upload.onload = () => {
      if (requestEpoch === accountEpoch && xhrRef.current === xhr) report(t('js_foot_processing', 'Готовлю рабочую копию…'), 'busy')
    }
    xhr.onload = async () => {
      if (xhrRef.current !== xhr) return
      xhrRef.current = null
      if (requestEpoch !== accountEpoch || pageSignal?.aborted) return
      let data = {}
      try { data = JSON.parse(xhr.responseText) } catch { /* use the translated fallback */ }
      if (xhr.status < 200 || xhr.status >= 300) {
        fail(typeof data.detail === 'string' ? data.detail : '')
        return
      }
      try {
        await onAdded?.(data)
        if (requestEpoch === accountEpoch && !pageSignal?.aborted) report(t('js_foot_added', 'Добавлено в библиотеку.'), 'success')
      } catch (error) {
        if (requestEpoch === accountEpoch && !pageSignal?.aborted) fail(error?.message || '')
      }
    }
    xhr.onerror = () => {
      if (xhrRef.current !== xhr) return
      xhrRef.current = null
      // P 83c7006: связь оборвалась после отправки — сервер мог уже сохранить файл.
      if (requestEpoch === accountEpoch) report(t('js_foot_upload_uncertain',
        'Связь прервалась: файл мог уже добавиться. Проверьте раздел «Своё»; если файла там нет, можно безопасно выбрать тот же файл ещё раз.'), 'error')
    }
    xhr.onabort = () => { if (xhrRef.current === xhr) xhrRef.current = null }
    report(t('js_foot_uploading', 'Загружаю: {n}%').replace('{n}', 0), 'busy')
    xhr.send(file)
  }

  async function addLink(event) {
    event.preventDefault()
    const value = url.trim()
    if (!value || linkLoading) return
    const requestEpoch = accountEpoch
    const controller = new AbortController()
    setLinkLoading(true)
    report(t('js_foot_linking', 'Скачиваю и готовлю: обычно до минуты…'), 'busy')
    try {
      const response = await fetch('/api/footage/link', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: value }),
        signal: controller.signal,
      })
      const data = await response.json().catch(() => ({}))
      if (requestEpoch !== accountEpoch || controller.signal.aborted || pageSignal?.aborted) return
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '')
      await onAdded?.(data)
      if (alive.current) setUrl('')
      if (requestEpoch === accountEpoch && !pageSignal?.aborted) report(t('js_foot_added', 'Добавлено в библиотеку.'), 'success')
    } catch (error) {
      if (requestEpoch === accountEpoch && !pageSignal?.aborted && error?.name !== 'AbortError') {
        report(workRefusalMessage(error?.message, t, t('js_foot_add_err', 'Не удалось добавить видео.')), 'error')
      }
    } finally {
      if (alive.current) setLinkLoading(false)
    }
  }

  return <details className="disclosure clip__foot-add" hidden={!visible} open={expanded}
    onToggle={event => onExpandedChange?.(event.currentTarget.open)}>
    <summary>{t('js_foot_add', 'Добавить своё видео или фото')}</summary>
    <div className="clip__foot-addbody">
      <div className="clip__foot-addrow">
        <input type="file" className="vh clip__foot-file" id={`footfile-${domKey}`} accept={FILE_ACCEPT}
          onChange={event => { const file = event.currentTarget.files?.[0]; if (file) upload(file, event.currentTarget) }} />
        <label className="clip__ghost clip__foot-filebtn" htmlFor={`footfile-${domKey}`}>
          {t('js_foot_file', 'Выбрать файл')}</label>
        <span className="clip__foot-filehint">
          {t('js_foot_file_hint', 'Видео или фото (mp4, mov, webm, jpg, png, webp) до {n} МБ; до {m} своих файлов. Из длинного видео берутся первые три минуты. Свои файлы удаляются через {d} суток.')
            .replace('{n}', uploadMb || 500).replace('{m}', ownLimit || 30).replace('{d}', ownRetentionDays || 10)}
        </span>
      </div>
      <form className="clip__foot-addrow clip__foot-linkrow" hidden={!linksAllowed} onSubmit={addLink}>
        <label className="vh" htmlFor={`footurl-${domKey}`}>{t('js_foot_url', 'Ссылка на YouTube')}</label>
        <input type="url" className="clip__music-q clip__foot-url" id={`footurl-${domKey}`} maxLength={500}
          autoComplete="off" placeholder={t('js_foot_url', 'Ссылка на YouTube')} value={url}
          onChange={event => setUrl(event.target.value)} />
        <button type="submit" className="clip__ghost clip__foot-linkbtn" disabled={linkLoading}>
          {t('js_foot_link', 'Добавить по ссылке')}</button>
      </form>
      <p className={`clip__foot-addstatus${status?.kind ? ` is-${status.kind}` : ''}`} aria-live="polite">{status?.text ?? ''}</p>
    </div>
  </details>
}
