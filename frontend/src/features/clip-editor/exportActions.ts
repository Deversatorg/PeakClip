import { downloadUrl } from '../../clipRating.js'
import { forceDownload } from '../../download.js'
import { exportFilename } from './exportFilename'
import { exportUiStore } from './exportUiStore'

type Card = HTMLElement
type Translations = Record<string, string>
type BurnResult = { ok: boolean; error?: unknown }

/** Page data and effects still owned by the editor while its burn payload lives in legacy.js. */
export interface ExportPageEffects {
  clipFileLinks(card: Card): { wideUrl?: string; verticalUrl?: string } | null
  clipTitle(card: Card): string
  isValidClipUrl(url: unknown): boolean
  t(tr: Translations, key: string, fallback: string): string
  unbakedDecor(card: Card): unknown
  unbakedCards(): Card[]
  burnSingleCard(card: Card, tr: Translations): Promise<BurnResult>
  stageCard(key: string | undefined): Card | null
  currentJob(): unknown
}

/** One instance per initLegacy call, so a previous page cannot own the next page's batch state. */
export function createExportActions(effects: ExportPageEffects) {
  let isBatchBurning = false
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
        if (ok) return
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
        btn.style.pointerEvents = ''
        btn.style.opacity = ''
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
        if (ok || !status) return
        status.textContent = t(tr, 'js_dl_source_err', 'Исходник не скачался. Обновите страницу и попробуйте ещё раз.')
        status.className = 'clip__title-status is-error'
      })
  }

  /** Skip the expensive render when the file already matches the editor. */
  async function burnAndDownload(card: Card, tr: Translations): Promise<void> {
    if (card.dataset.burning) return
    if (!effects.unbakedDecor(card)) {
      downloadCard(card)
      return
    }
    const res = await effects.burnSingleCard(card, tr)
    if (res.ok) downloadCard(effects.stageCard(card.dataset.clipKey) || card)
  }

  /** Render each distinct visible file once. A bad card must not keep the batch controls locked. */
  async function burnAllCards(tr: Translations, fromCard: Card | null): Promise<void> {
    if (isBatchBurning) return
    const jobId = effects.currentJob()
    const allBtns = Array.from(document.querySelectorAll<HTMLButtonElement>('.btn--burn-all'))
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
      allBtns.forEach(b => {
        b.textContent = t(tr, 'js_burn_all_none', 'Во всех клипах всё вшито')
        setTimeout(() => {
          b.textContent = b.dataset.idleText || t(tr, 'js_burn_all_btn', 'Вшить во все клипы')
        }, 3000)
      })
      say(t(tr, 'js_burn_all_none', 'Во всех клипах всё вшито'))
      return
    }

    isBatchBurning = true
    exportUiStore.setBatchBusy(true)
    allBtns.forEach(b => {
      if (!b.dataset.idleText) b.dataset.idleText = b.textContent!.trim()
      b.disabled = true
      b.classList.add('is-burning')
      b.textContent = progress(0)
    })

    let doneCount = 0
    let failedCount = 0
    for (let i = 0; i < cards.length; i++) {
      if (effects.currentJob() !== jobId) break
      const card = cards[i]!
      allBtns.forEach(b => { b.textContent = progress(i + 1) })
      if (card !== fromCard) say(progress(i + 1))
      // A broken card must not leave the batch and export menu busy forever.
      let res: BurnResult
      try {
        res = await effects.burnSingleCard(card, tr)
      } catch (err) {
        console.error('Burn failed', err)
        res = { ok: false, error: err }
      }
      if (res.ok) doneCount++
      else failedCount++
    }

    isBatchBurning = false
    exportUiStore.setBatchBusy(false)
    if (effects.currentJob() !== jobId) return
    const summary = failedCount === 0
      ? t(tr, 'js_burn_all_done', '✓ Вшито во все клипы') + ` (${doneCount})`
      : t(tr, 'js_burn_all_partial', 'Вшито {done} из {total}')
          .replace('{done}', String(doneCount)).replace('{total}', String(cards.length)) +
        ` (${failedCount} ${t(tr, 'js_burn_all_failed', 'с ошибкой')})`
    say(summary, failedCount === 0 ? 'is-success' : 'is-error')
    allBtns.forEach(b => {
      b.disabled = false
      b.classList.remove('is-burning')
      if (failedCount === 0) b.classList.add('is-success')
      b.textContent = summary
      setTimeout(() => {
        b.classList.remove('is-success')
        b.textContent = b.dataset.idleText || t(tr, 'js_burn_all_btn', 'Вшить во все клипы')
      }, 4500)
    })
  }

  return {
    get isBatchBurning() { return isBatchBurning },
    startDownload,
    downloadSource,
    burnAndDownload,
    burnAllCards,
  }
}
