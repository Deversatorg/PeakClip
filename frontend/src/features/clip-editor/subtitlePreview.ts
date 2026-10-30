import type { SubtitleState } from './subtitleModel'

export type SubtitlePreviewResult = 'shown' | 'empty' | 'failed' | 'stale'

export interface SubtitlePreviewOverlay {
  /** createCanvas: со вставкой JASSUB рисует на своём слое поверх составного кадра (P 086a6c8). */
  show(video: HTMLVideoElement, params: Record<string, string>,
    createCanvas?: (() => HTMLCanvasElement) | null): Promise<SubtitlePreviewResult>
  hide(): void | Promise<void>
  isOn(video: HTMLVideoElement): boolean
  /** Статичный кадр с субтитрами от сервера, если JASSUB не запустился (P 9d3f9e4). */
  fallback?(video: HTMLVideoElement, params: Record<string, string>, box: HTMLElement,
    onError: (failed: boolean) => void): Promise<'shown' | 'failed'>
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
    // Со вставкой виден чистый составной кадр, а не файл с вшитыми субтитрами:
    // даже совпадающий стиль рисуется поверх него (P 086a6c8).
    const box = card.querySelector<HTMLElement>('.clip__preview-box')
    const footagePreview = !!box && box.classList.contains('has-footage')
    if (!card.classList.contains('is-live') && !footagePreview) {
      hideWithNote('')
      return
    }
    // A failed clean-master load must never put a second subtitle canvas over a baked MP4.
    if (!footagePreview && !fileClean && !player.dataset.footBase) {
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
    const signature = JSON.stringify({ ...params, footage: footagePreview })
    if (player.dataset.subsSig === signature && this.ports.overlay.isOn(player)) return

    const createCanvas = footagePreview && box ? () => {
      const canvas = document.createElement('canvas')
      canvas.className = 'clip__subtitle-composite'
      canvas.setAttribute('aria-hidden', 'true')
      box.insertBefore(canvas, box.querySelector('.clip__title-overlay'))
      return canvas
    } : null
    const result = await this.ports.overlay.show(player, params, createCanvas)
    if (call !== this.sequence || !this.ports.isCurrent(card)) return
    if (result === 'shown') player.dataset.subsSig = signature
    else delete player.dataset.subsSig
    const failedNote = () => this.ports.translate('js_subs_note_failed',
      'Предпросмотр субтитров не загрузился. В файл они всё равно лягут по «Вшить в MP4».')
    if (result === 'failed' && this.ports.overlay.fallback && box?.isConnected) {
      // JASSUB не запустился: сервер нарисует кадр на паузе.
      const shown = await this.ports.overlay.fallback(player, params, box, failed => {
        if (call === this.sequence && this.ports.isCurrent(card)) this.ports.setNote(card, failed ? failedNote()
          : this.ports.translate('js_subs_note_static',
            'Статичный предпросмотр: остановите видео на нужном кадре, чтобы увидеть субтитры.'))
      })
      if (call !== this.sequence || !this.ports.isCurrent(card)) return
      if (shown === 'failed') this.ports.setNote(card, failedNote())
    } else if (result === 'failed') this.ports.setNote(card, failedNote())
    else if (result === 'empty') this.ports.setNote(card, this.ports.translate('js_subs_note_empty',
      'В этом клипе не нашлось речи для субтитров.'))
  }
}
