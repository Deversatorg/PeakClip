import type { SubtitleState } from './subtitleModel'

export type SubtitlePreviewResult = 'shown' | 'empty' | 'failed' | 'stale'

export interface SubtitlePreviewOverlay {
  show(video: HTMLVideoElement, params: Record<string, string>): Promise<SubtitlePreviewResult>
  hide(): void | Promise<void>
  isOn(video: HTMLVideoElement): boolean
}

export interface SubtitlePreviewPorts {
  overlay: SubtitlePreviewOverlay
  isCurrent(card: HTMLElement): boolean
  selection(key: string): SubtitleState
  hasBaseline(key: string): boolean
  isCleanFile(key: string): boolean
  hasUnbaked(card: HTMLElement): boolean
  clipUrl(card: HTMLElement): string
  swapBase(video: HTMLVideoElement, clean: boolean): void
  applyColor(card: HTMLElement): void
  setNote(card: HTMLElement, note: string): void
  translate(key: string, fallback: string): string
}

/** Coordinates the video base and subtitle canvas for the active editor card. */
export class SubtitlePreviewController {
  private sequence = 0
  private readonly ports: SubtitlePreviewPorts

  constructor(ports: SubtitlePreviewPorts) { this.ports = ports }

  close(): void {
    this.sequence++
    void this.ports.overlay.hide()
  }

  async update(card: HTMLElement | null): Promise<void> {
    if (!card || !this.ports.isCurrent(card)) return
    const call = ++this.sequence
    const player = card.querySelector<HTMLVideoElement>('.clip__player')
    const input = card.querySelector<HTMLInputElement>('.clip__title-input')
    if (!player || !input || !card.dataset.words) {
      void this.ports.overlay.hide()
      return
    }

    const key = input.dataset.clipId || ''
    const state = this.ports.selection(key)
    const fileClean = this.ports.isCleanFile(key)
    if (this.ports.hasBaseline(key)) {
      const live = this.ports.hasUnbaked(card)
      card.classList.toggle('is-live', live)
      card.classList.toggle('is-baked', !live)
      const footage = !!card.querySelector('.clip__preview-box.has-footage')
      if (live && !fileClean) {
        this.ports.swapBase(player, true)
        if (player.dataset.footBase) player.dataset.liveBase = '1'
      } else if (player.dataset.liveBase) {
        delete player.dataset.liveBase
        if (!footage) this.ports.swapBase(player, false)
      }
      this.ports.applyColor(card)
    }

    const hideWithNote = (note: string): void => {
      void this.ports.overlay.hide()
      this.ports.setNote(card, note)
    }
    if (!card.classList.contains('is-live')) {
      hideWithNote('')
      return
    }
    if (card.querySelector('.clip__preview-box.has-footage')) {
      hideWithNote(state.enabled ? this.ports.translate('js_subs_note_footage',
        'Со вставкой субтитры видны после «Вшить в MP4».') : '')
      return
    }
    // A failed clean-master load must never put a second subtitle canvas over a baked MP4.
    if (!fileClean && !player.dataset.footBase) {
      hideWithNote(this.ports.translate('js_subs_note_burned',
        'Не открылся исходник клипа, поэтому новый вид субтитров виден только после «Вшить и скачать».'))
      return
    }
    if (!state.enabled) {
      hideWithNote('')
      return
    }

    this.ports.setNote(card, '')
    let clip = this.ports.clipUrl(card)
    try { clip = decodeURI(clip) }
    catch { /* The URL may already be decoded. */ }
    const params = { clip, style: state.style, position: state.position,
      target: card.classList.contains('clip--v') ? 'vertical' : 'horizontal' }
    const signature = JSON.stringify(params)
    if (player.dataset.subsSig === signature && this.ports.overlay.isOn(player)) return

    const result = await this.ports.overlay.show(player, params)
    if (call !== this.sequence || !this.ports.isCurrent(card)) return
    if (result === 'shown') player.dataset.subsSig = signature
    else delete player.dataset.subsSig
    if (result === 'failed') this.ports.setNote(card, this.ports.translate('js_subs_note_failed',
      'Предпросмотр субтитров не загрузился. В файл они всё равно лягут по «Вшить в MP4».'))
    else if (result === 'empty') this.ports.setNote(card, this.ports.translate('js_subs_note_empty',
      'В этом клипе не нашлось речи для субтитров.'))
  }
}
