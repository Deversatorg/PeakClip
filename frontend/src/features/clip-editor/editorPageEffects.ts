import { healthStore } from '../run/healthStore'
import { refreshExpiredMedia } from '../../shared/media/refreshExpiredMedia'
import type { EditorPageContext } from './editorPageContext'

/** Слушатели и асинхронные эффекты одной страницы редактора (6.6г-в). */
export interface EditorPageEffectPorts {
  reducedMotion: boolean
  serviceMode(enabled: boolean): void
  syncManage(): void
  syncStage(): void
  syncCta(target: EventTarget | null): void
  startDownload(link: HTMLAnchorElement): void
}

export function startEditorPageEffects(page: EditorPageContext, ports: EditorPageEffectPorts): void {
  const signal = page.view.signal

  // Открываем секции при прокрутке и изменении окна. Даже если браузер не
  // поддерживает IntersectionObserver, секция не остаётся невидимой.
  const items = [...document.querySelectorAll<HTMLElement>('.reveal')]
  if (ports.reducedMotion) items.forEach(el => el.classList.add('in'))
  else {
    let queued = false
    function check() {
      queued = false
      if (signal.aborted) return
      for (let i = items.length - 1; i >= 0; i--) {
        const item = items[i]
        if (item && item.getBoundingClientRect().top < window.innerHeight * 0.92) {
          item.classList.add('in')
          items.splice(i, 1)
        }
      }
      if (!items.length) {
        window.removeEventListener('scroll', onTick)
        window.removeEventListener('resize', onTick)
      }
    }
    function onTick() { if (!queued) { queued = true; requestAnimationFrame(check) } }
    window.addEventListener('scroll', onTick, { passive: true, signal })
    window.addEventListener('resize', onTick, { signal })
    check()
  }

  // Сервисный режим определяет доступность удаления, дорезки и замены.
  void healthStore.load().then(({ data }) => {
    if (signal.aborted) return
    ports.serviceMode(typeof data === 'object' && data !== null && 'auth' in data && data.auth === true)
    ports.syncManage()
  }).catch(() => {})

  window.addEventListener('peakclip:lang', () => {
    if (!document.getElementById('clipsList')) return
    ports.syncStage()
  }, { signal })

  const syncCta = (event: Event) => ports.syncCta(event.target)
  document.addEventListener('click', syncCta, { signal })
  document.addEventListener('input', syncCta, { signal })

  document.addEventListener('click', (event) => {
    const link = (event.target as Element | null)?.closest<HTMLAnchorElement>('.clip__download, a[download]')
    if (!link?.href || link.href.startsWith('blob:') || link.href.startsWith('data:')) return
    event.preventDefault()
    event.stopPropagation()
    ports.startDownload(link)
  }, { signal })

  // Ошибка медиа не всплывает: один capture-слушатель обслуживает плеер и плитки.
  document.addEventListener('error', refreshExpiredMedia, { capture: true, signal })
}
