export type MusicPlaybackMode = 'listen' | 'try' | 'solo' | null

export interface MusicPlaybackCallbacks {
  onStop: (card: HTMLElement | null) => void
  onFrame: () => void
  onPreviewError: () => void
}

export interface MusicPlaybackState {
  audio: HTMLAudioElement | null
  mode: MusicPlaybackMode
  trackId: string | null
  card: HTMLElement | null
  player: HTMLMediaElement | null
  clipVolume: number
  stopAt: number
  retried: boolean
  full: boolean
  raf: number
  enterTimer: ReturnType<typeof setTimeout> | 0
}

/** Owns the page-wide music audio element and the lifecycle of its playback. */
export class MusicPlaybackAdapter implements MusicPlaybackState {
  audio: HTMLAudioElement | null = null
  mode: MusicPlaybackMode = null
  trackId: string | null = null
  card: HTMLElement | null = null
  player: HTMLMediaElement | null = null
  clipVolume = 1
  stopAt = 0
  retried = false
  full = false
  raf = 0
  enterTimer: ReturnType<typeof setTimeout> | 0 = 0

  private readonly callbacks: MusicPlaybackCallbacks
  private readonly playerListeners = new Map<string, EventListener>()

  constructor(callbacks: MusicPlaybackCallbacks) {
    this.callbacks = callbacks
  }

  getAudio(): HTMLAudioElement {
    if (!this.audio) {
      const audio = new Audio()
      audio.preload = 'auto'
      audio.addEventListener('ended', this.stop)
      const audioTimeUpdate = () => {
        if ((this.mode === 'try' || this.mode === 'solo') && audio.currentTime >= this.stopAt) {
          this.stop()
          return
        }
        this.callbacks.onFrame()
      }
      audio.addEventListener('timeupdate', audioTimeUpdate)
      audio.addEventListener('playing', this.callbacks.onFrame)
      audio.addEventListener('error', this.callbacks.onPreviewError)
      this.audio = audio
    }
    return this.audio
  }

  stop = (): void => {
    const { audio, player, card } = this
    if (this.enterTimer) clearTimeout(this.enterTimer)
    this.enterTimer = 0
    audio?.pause()
    if (player) {
      player.volume = this.clipVolume
      for (const [type, listener] of this.playerListeners) player.removeEventListener(type, listener)
    }
    this.playerListeners.clear()
    cancelAnimationFrame(this.raf)
    this.raf = 0
    this.mode = null
    this.trackId = null
    this.player = null
    this.card = null
    this.full = false
    this.callbacks.onStop(card)
  }

  listen({ card, trackId, url }: { card: HTMLElement; trackId: string; url: string }): HTMLAudioElement | null {
    const same = this.mode === 'listen' && this.trackId === trackId
    this.stop()
    if (same || !trackId || !url) return null
    const audio = this.getAudio()
    this.mode = 'listen'
    this.trackId = trackId
    this.card = card
    this.retried = false
    audio.src = url
    audio.currentTime = 0
    audio.volume = 1
    void audio.play().catch(this.stop)
    return audio
  }

  cue({
    card, trackId, mode, url, start, stopAt, volume, full = false,
  }: {
    card: HTMLElement
    trackId: string
    mode: 'try' | 'solo'
    url: string
    start: number
    stopAt: number
    volume: number
    full?: boolean
  }): HTMLAudioElement {
    const audio = this.getAudio()
    this.mode = mode
    this.trackId = trackId
    this.card = card
    this.retried = false
    this.full = full
    this.stopAt = stopAt
    audio.src = url
    audio.currentTime = start
    audio.volume = volume
    this.runHead()
    return audio
  }

  tryOnPlayer({
    card, player, audio, startAt, lead, clipVolume,
  }: {
    card: HTMLElement
    player: HTMLMediaElement | null
    audio: HTMLAudioElement
    startAt: number
    lead: number
    clipVolume: number
  }): void {
    if (player) {
      this.player = player
      this.clipVolume = player.volume
      player.volume = clipVolume
      player.currentTime = startAt
      for (const type of ['pause', 'ended', 'timeupdate']) {
        const listener: EventListener = type === 'timeupdate' ? this.callbacks.onFrame : this.stop
        this.playerListeners.set(type, listener)
        player.addEventListener(type, listener)
      }
      void player.play().catch(() => {})
    }
    this.enterTimer = setTimeout(() => {
      this.enterTimer = 0
      if (this.mode === 'try' && this.card === card) void audio.play().catch(this.stop)
    }, player ? lead * 1000 : 0)
  }

  setMusicVolume(value: number): void {
    if (this.audio && (this.mode === 'try' || this.mode === 'solo')) this.audio.volume = value
  }

  setClipVolume(value: number): void {
    if (this.player && this.mode === 'try') this.player.volume = value
  }

  runHead(): void {
    cancelAnimationFrame(this.raf)
    const frame = () => {
      if (this.mode !== 'try' && this.mode !== 'solo') return
      this.callbacks.onFrame()
      this.raf = requestAnimationFrame(frame)
    }
    this.raf = requestAnimationFrame(frame)
  }
}
