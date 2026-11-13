import { downloadUrl } from '../../clipRating.js'
import { forceDownload } from '../../download.js'
import { exportFilename } from './exportFilename'
import { batchBurnStore, type BatchBurnStore } from './batchBurnStore'
import { exportUiStore } from './exportUiStore'

type Card = HTMLElement
type Translations = Record<string, string>
type BurnResult = { ok: boolean; error?: unknown }

/** Page data and effects supplied by editorPageActions and editorPageWiring. */
export interface ExportPageEffects {
  clipFileLinks(card: Card): { wideUrl?: string | null; verticalUrl?: string | null } | null
  clipTitle(card: Card): string
  isValidClipUrl(url: unknown): boolean
  t(tr: Translations, key: string, fallback: string): string
  unbakedDecor(card: Card): unknown
  unbakedCards(): Card[]
  burnSingleCard(card: Card, tr: Translations): Promise<BurnResult>
  stageCard(key: string | undefined): Card | null
  currentJob(): unknown
}

/** One instance per editor page, so a previous page cannot own the next page's batch state. */
export function createExportActions(effects: ExportPageEffects, batch: BatchBurnStore = batchBurnStore) {
  let isBatchBurning = false
  let disposed = false
  const owner = {}
  const { t } = effects

  /** The card's signed URL may have expired. POST /download refreshes it and records the beta download signal.
   * null means a local link with no file id; false means the refresh failed and must not fall back to an inline URL. */
  async function freshDownloadUrl(btn: HTMLAnchorElement, filename: string): Promise<string | null | false> {
    if (!btn.classList.contains('clip__download')) return null
    const card = btn.closest('.clip')
    const player = card?.querySelector<HTMLElement>('.clip__player')
    const fileId = player?.dataset.fileId
    if (!fileId) return null // Local /files links do not expire.
    return (await downloadUrl(fileId, filename)) || false
  }

  function startDownload(btn: HTMLAnchorElement): void {
    if (disposed) return
    const filename = btn.getAttribute('download')
      || decodeURIComponent((String(btn.href).split('?')[0] || '').split('/').pop() || 'clip.mp4')
    btn.style.pointerEvents = 'none'
    btn.style.opacity = '0.7'

    freshDownloadUrl(btn, filename)
      .then((fresh) => {
        if (fresh === false) return false
        if (fresh) btn.href = fresh
        return forceDownload(fresh || btn.href, filename)
      })
      .then((ok) => {
        if (ok || disposed) return
        const card = btn.closest('.clip, .cliptile')
        const status = card?.querySelector('.clip__title-status')
        const lang = localStorage.getItem('ui_lang') || 'ru'
        const translations = (window as Window & { translations?: Record<string, Translations> }).translations
        const dict = translations?.[lang] || {}
        const text = dict.js_dl_err || 'Файл не скачался. Обновите страницу и попробуйте ещё раз.'
        if (status) {
          status.textContent = text
          status.className = 'clip__title-status is-error'
        } else {
          window.alert(text)
        }
      })
      .finally(() => {
        if (!disposed) {
          btn.style.pointerEvents = ''
          btn.style.opacity = ''
        }
      })
  }

  function downloadCard(card: Card | null): void {
    const btn = card?.querySelector<HTMLAnchorElement>('.clip__download')
    if (btn?.href) startDownload(btn)
  }

  /** Download the clean master in the card's selected orientation. */
  function downloadSource(card: Card, tr: Translations): void {
    const input = card.querySelector('.clip__title-input')
    const btn = card.querySelector<HTMLElement>('.clip__download')
    if (!input || !btn) return
    const links = effects.clipFileLinks(card)
    const vertical = btn.dataset.fmt === '9:16' && effects.isValidClipUrl(links?.verticalUrl)
    const clip = vertical ? links?.verticalUrl : links?.wideUrl
    const url = '/api/clips/source?' + new URLSearchParams({
      clip: decodeURI(clip as string), target: vertical ? 'vertical' : 'horizontal',
    }).toString()
    const title = effects.clipTitle(card).trim() || 'clip'
    const status = card.querySelector('.clip__title-status')
    forceDownload(url, exportFilename(`${title} — ${t(tr, 'js_dl_source_name', 'исходник')}`, clip))
      .then(ok => {
        if (ok || !status || disposed) return
        status.textContent = t(tr, 'js_dl_source_err', 'Исходник не скачался. Обновите страницу и попробуйте ещё раз.')
        status.className = 'clip__title-status is-error'
      })
  }

  /** Skip the expensive render when the file already matches the editor. */
  async function burnAndDownload(card: Card, tr: Translations): Promise<void> {
    if (disposed) return
    if (card.dataset.burning) return
    if (!effects.unbakedDecor(card)) {
      downloadCard(card)
      return
    }
    const res = await effects.burnSingleCard(card, tr)
    if (!disposed && res.ok) downloadCard(effects.stageCard(card.dataset.clipKey) || card)
  }

  /** Render each distinct visible file once. A bad card must not keep the batch controls locked. */
  async function burnAllCards(tr: Translations, fromCard: Card | null): Promise<void> {
    if (disposed || isBatchBurning) return
    const jobId = effects.currentJob()
    const cards = effects.unbakedCards()
    const note = fromCard?.querySelector('.clip__title-status')
    const say = (text: string, cls = '') => {
      if (!note) return
      note.textContent = text
      note.className = 'clip__title-status' + (cls ? ' ' + cls : '')
    }
    const progress = (done: number) => t(tr, 'js_burn_all_progress', 'Вшиваю ({done}/{total})…')
      .replace('{done}', String(done)).replace('{total}', String(cards.length))

    if (!cards.length) {
      batch.nothing(t(tr, 'js_burn_all_none', 'Во всех клипах всё вшито'), owner)
      say(t(tr, 'js_burn_all_none', 'Во всех клипах всё вшито'))
      return
    }

    isBatchBurning = true
    exportUiStore.setBatchBusy(true, owner)
    // Кнопка в шапке выключена и считает клипы (BurnAllButton).
    batch.start(progress(0), owner)

    let doneCount = 0
    let failedCount = 0
    for (let i = 0; i < cards.length; i++) {
      if (disposed || effects.currentJob() !== jobId) break
      const card = cards[i]!
      batch.progress(progress(i + 1), owner)
      if (card !== fromCard) say(progress(i + 1))
      // A broken card must not leave the batch and export menu busy forever.
      let res: BurnResult
      try {
        res = await effects.burnSingleCard(card, tr)
      } catch (err) {
        console.error('Burn failed', err)
        res = { ok: false, error: err }
      }
      if (disposed) return
      if (res.ok) doneCount++
      else failedCount++
    }

    isBatchBurning = false
    exportUiStore.setBatchBusy(false, owner)
    // Прогон сменился посреди пакета: итог прошлого прогона никому не нужен,
    // а кнопка не должна остаться выключенной.
    if (effects.currentJob() !== jobId) { batch.reset(owner); return }
    const summary = failedCount === 0
      ? t(tr, 'js_burn_all_done', '✓ Вшито во все клипы') + ` (${doneCount})`
      : t(tr, 'js_burn_all_partial', 'Вшито {done} из {total}')
          .replace('{done}', String(doneCount)).replace('{total}', String(cards.length)) +
        ` (${failedCount} ${t(tr, 'js_burn_all_failed', 'с ошибкой')})`
    say(summary, failedCount === 0 ? 'is-success' : 'is-error')
    batch.finish(summary, failedCount === 0, owner)
  }

  function dispose(): void {
    disposed = true
    isBatchBurning = false
    exportUiStore.setBatchBusy(false, owner)
    batch.reset(owner)
  }

  return {
    get isBatchBurning() { return isBatchBurning },
    startDownload,
    downloadSource,
    burnAndDownload,
    burnAllCards,
    dispose,
  }
}
