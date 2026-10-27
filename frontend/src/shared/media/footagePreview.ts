import type { FootagePick } from './footage'
import {
  footageBand,
  footageCatchUp,
  footageClock,
  footageCover,
  footageDrift,
  footageGeometry,
  footagePlacement,
} from './footage'

export interface FootagePreviewOptions {
  box: HTMLElement
  player: HTMLVideoElement
  canvas: HTMLCanvasElement
  video: HTMLVideoElement
  getPick: () => FootagePick | null
  getGradeFilter: () => string
  thumbUrl: (id: string) => string
}

const MEDIA_EVENTS = [
  'play', 'pause', 'seeked', 'timeupdate', 'ended', 'loadeddata',
  'durationchange', 'volumechange',
] as const

/** Owns the canvas preview for one clip's footage insertion. */
export class FootagePreviewAdapter {
  private readonly options: FootagePreviewOptions
  private thumb: HTMLImageElement | null = null
  private frame: HTMLCanvasElement | null = null
  private frameId = ''
  private raf = 0
  private disposed = false
  private readonly listeners = new Map<string, EventListener>()

  constructor(options: FootagePreviewOptions) {
    this.options = options
    for (const type of MEDIA_EVENTS) {
      const listener: EventListener = () => this.onMedia(type)
      this.listeners.set(type, listener)
      options.player.addEventListener(type, listener)
    }
  }

  update(): void {
    if (this.disposed) return
    const { video, player } = this.options
    const pick = this.options.getPick()
    const src = pick?.ready ? `/api/footage/${encodeURIComponent(pick.id)}/preview` : ''
    if (video.dataset.src !== src) {
      video.dataset.src = src
      if (src) video.src = src
      else {
        video.removeAttribute('src')
        video.load()
      }
    }
    this.ensureThumb(pick?.id || '')
    if (pick) {
      video.volume = Math.min(1, Math.max(0, Number(pick.volume) || 0))
      video.muted = player.muted || !(pick.volume > 0)
    } else {
      this.clearThumb()
      this.frame = null
      this.frameId = ''
    }
    this.syncClock()
    if (!player.paused && !player.ended && pick) this.startLoop()
    else this.stopLoop()
    this.draw()
  }

  draw(): void {
    if (this.disposed) return
    const { box, player, canvas, video } = this.options
    const pick = this.options.getPick()
    if (!pick || !box.classList.contains('has-footage')) return
    const width = canvas.clientWidth
    const height = canvas.clientHeight
    if (!width || !height) return
    const ratio = window.devicePixelRatio || 1
    const pixelWidth = Math.round(width * ratio)
    const pixelHeight = Math.round(height * ratio)
    if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
      canvas.width = pixelWidth
      canvas.height = pixelHeight
    }
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
    ctx.fillStyle = '#000'
    ctx.fillRect(0, 0, width, height)
    const geo = footageGeometry(width, height, pick)
    if (player.readyState >= 2 && player.videoWidth) {
      const band = footageBand(player.videoWidth, player.videoHeight, width, geo.clipH, pick.focus)
      ctx.filter = this.options.getGradeFilter() || 'none'
      ctx.drawImage(player, band.sx, band.sy, band.sw, band.sh, 0, geo.clipY, width, geo.clipH)
      ctx.filter = 'none'
    }
    const media = this.footageFrame(video, pick.id)
    if (!media) return
    const dimensions = media as CanvasImageSource & {
      videoWidth?: number; videoHeight?: number
      naturalWidth?: number; naturalHeight?: number
      width?: number; height?: number
    }
    const mediaWidth = dimensions.videoWidth || dimensions.naturalWidth || dimensions.width || 0
    const mediaHeight = dimensions.videoHeight || dimensions.naturalHeight || dimensions.height || 0
    if (!mediaWidth || !mediaHeight) return
    const place = footagePlacement(mediaWidth, mediaHeight, width, geo.footH, pick.scale)
    ctx.save()
    ctx.beginPath()
    ctx.rect(0, geo.footY, width, geo.footH)
    ctx.clip()
    if (place.fill) {
      const cover = footageCover(mediaWidth, mediaHeight, width, geo.footH)
      ctx.filter = 'blur(12px) brightness(0.85)'
      ctx.drawImage(media, cover.sx, cover.sy, cover.sw, cover.sh, 0, geo.footY, width, geo.footH)
      ctx.filter = 'none'
    }
    ctx.drawImage(media, place.dx, geo.footY + place.dy, place.dw, place.dh)
    ctx.restore()
  }

  dispose(): void {
    if (this.disposed) return
    this.disposed = true
    this.stopLoop()
    for (const [type, listener] of this.listeners) this.options.player.removeEventListener(type, listener)
    this.listeners.clear()
    this.clearThumb()
    this.frame = null
    this.frameId = ''
  }

  private onMedia(type: string): void {
    if (this.disposed) return
    this.syncClock()
    if (type === 'play') this.startLoop()
    if (type === 'pause' || type === 'ended') this.stopLoop()
    this.draw()
  }

  private ensureThumb(id: string): void {
    if (this.thumb?.dataset.footId === id) return
    this.clearThumb()
    this.frame = null
    this.frameId = ''
    if (!id) return
    const thumb = new Image()
    thumb.dataset.footId = id
    thumb.onload = () => this.draw()
    thumb.src = this.options.thumbUrl(id)
    this.thumb = thumb
  }

  private clearThumb(): void {
    if (!this.thumb) return
    this.thumb.onload = null
    this.thumb.onerror = null
    this.thumb.src = ''
    this.thumb = null
  }

  private footageFrame(video: HTMLVideoElement, id: string): CanvasImageSource | null {
    if (video.readyState >= 2 && video.videoWidth && !video.seeking) {
      if (!this.frame) this.frame = document.createElement('canvas')
      if (this.frame.width !== video.videoWidth || this.frame.height !== video.videoHeight) {
        this.frame.width = video.videoWidth
        this.frame.height = video.videoHeight
      }
      this.frame.getContext('2d')?.drawImage(video, 0, 0)
      this.frameId = id
      return this.frame
    }
    if (this.frame && this.frameId === id) return this.frame
    return this.thumb?.complete && this.thumb.naturalWidth ? this.thumb : null
  }

  private syncClock(): void {
    const { player, video } = this.options
    const pick = this.options.getPick()
    if (!pick || !video.getAttribute('src')) return
    const want = footageClock(pick.start, player.currentTime, pick.duration)
    const drift = footageDrift(want, video.currentTime || 0, video.duration || pick.duration)
    const seek = () => {
      if (video.seeking) return
      try { video.currentTime = want } catch { /* Metadata has not loaded yet. */ }
    }
    if (player.paused || player.ended) {
      video.playbackRate = 1
      if (!video.paused) video.pause()
      if (Math.abs(drift) > 0.05) seek()
      return
    }
    if (Math.abs(drift) > 1.5) {
      video.playbackRate = 1
      seek()
    } else {
      video.playbackRate = footageCatchUp(drift)
    }
    if (video.paused) void video.play().catch(() => {})
  }

  private startLoop(): void {
    if (!this.raf && !this.disposed) this.raf = requestAnimationFrame(this.loop)
  }

  private stopLoop(): void {
    if (this.raf) cancelAnimationFrame(this.raf)
    this.raf = 0
  }

  private readonly loop = (): void => {
    this.raf = 0
    if (this.disposed) return
    const { player } = this.options
    if (player.paused || player.ended) return
    this.syncClock()
    this.draw()
    this.startLoop()
  }
}
