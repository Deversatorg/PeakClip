export type Platform = 'twitch' | 'kick' | 'youtube'

const PLATFORMS = new Set<Platform>(['twitch', 'kick', 'youtube'])
const PLATFORM_EVENT = 'peakclip:platform'

type PlatformEvent = CustomEvent<{ platform?: unknown }>

export class PlatformStore {
  private readonly page: Document | null
  private readonly win: Window | null
  private platform: Platform
  private listeners = new Set<() => void>()
  private attached = false
  private stageReset: (() => void) | null = null

  constructor(
    page: Document | null = typeof document === 'undefined' ? null : document,
    win: Window | null = typeof window === 'undefined' ? null : window,
  ) {
    this.page = page
    this.win = win
    this.platform = this.readPlatform(page?.body.dataset.src)
  }

  getSnapshot = (): Platform => this.platform
  getServerSnapshot = (): Platform => this.platform

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    if (!this.attached) {
      this.attached = true
      this.page?.addEventListener('change', this.onChange)
      this.win?.addEventListener(PLATFORM_EVENT, this.onPlatformEvent)
    }
    return () => {
      this.listeners.delete(listener)
      if (!this.listeners.size && this.attached) {
        this.attached = false
        this.page?.removeEventListener('change', this.onChange)
        this.win?.removeEventListener(PLATFORM_EVENT, this.onPlatformEvent)
      }
    }
  }

  setPlatform = (value: unknown, syncForm = false): void => {
    const next = this.readPlatform(value)
    if (this.apply(next)) this.dispatchPlatform(next)

    if (syncForm) {
      const radio = this.page?.querySelector<HTMLInputElement>(
        `input[name="platform"][value="${next}"]`,
      )
      if (radio && !radio.checked) {
        radio.checked = true
        radio.dispatchEvent(new Event('change', { bubbles: true }))
      }
    }
  }

  registerStageReset = (reset: (() => void) | null): (() => void) => {
    this.stageReset = reset
    return () => {
      if (this.stageReset === reset) this.stageReset = null
    }
  }

  resetStage = (): void => {
    this.stageReset?.()
  }

  private readPlatform(value: unknown): Platform {
    return typeof value === 'string' && PLATFORMS.has(value as Platform)
      ? value as Platform
      : 'twitch'
  }

  private apply(next: Platform): boolean {
    const changed = next !== this.platform
    this.platform = next
    if (this.page) this.page.body.dataset.src = next
    if (changed) {
      this.stageReset?.()
      for (const listener of this.listeners) listener()
    }
    return changed
  }

  private dispatchPlatform(platform: Platform): void {
    if (this.win) {
      this.win.dispatchEvent(new CustomEvent(PLATFORM_EVENT, { detail: { platform } }))
    }
  }

  private onChange = (event: Event): void => {
    const target = event.target
    if (target instanceof HTMLInputElement && target.name === 'platform' && target.checked) {
      const next = this.readPlatform(target.value)
      if (this.apply(next)) this.dispatchPlatform(next)
    }
  }

  private onPlatformEvent = (event: Event): void => {
    const detail = (event as PlatformEvent).detail
    this.apply(this.readPlatform(detail?.platform))
  }
}

export const platformStore = new PlatformStore()
