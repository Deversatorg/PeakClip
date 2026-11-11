import { flushSync } from 'react-dom'
import { clipMediaStore } from './clipMediaStore'
import { colorPreviewStore } from './colorPreviewStore'

type RenderResult = Record<string, any>
type Links = { wideUrl?: string, verticalUrl?: string } | null

function nonempty(value: unknown): value is string { return typeof value === 'string' && value.trim() !== '' }

/** Apply the new file to the mounted player without replacing its element.
 * Other result effects (versions, title, subtitles, export) stay in the page
 * adapter until their stores own them in the next migration slice. */
export function applyClipMediaResult(card: HTMLElement, data: RenderResult, links: Links,
  applyColorPreview: (card: HTMLElement) => void): void {
  const player = card.querySelector<HTMLVideoElement>('.clip__player')
  if (!player) return
  const at = player.currentTime || 0
  const resume = !player.paused
  const files = data.files || {}
  const fileId = files.vertical || files.horizontal || player.dataset.fileId || ''
  const active = (nonempty(data.vertical_url) && data.vertical_url)
    || (nonempty(data.url) && data.url)
    || (links && (links.verticalUrl || links.wideUrl))
  if (!active) return
  delete player.dataset.liveBase
  flushSync(() => {
    clipMediaStore.set(card.dataset.clipKey!, active + '#t=' + Math.max(0.1, at), fileId, resume)
    if (data.color_grade) colorPreviewStore.setBaked(card.dataset.clipKey!, JSON.stringify(data.color_grade))
    else if (data.restored) colorPreviewStore.setBaked(card.dataset.clipKey!, null)
  })
  applyColorPreview(card)
}
