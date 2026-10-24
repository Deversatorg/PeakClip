/** Owns the active editor video element and its playback lifecycle. */
export class StageMedia {
  private activeVideo: HTMLVideoElement | null = null
  private readonly onLeave: () => void

  constructor(onLeave: () => void = () => {}) {
    this.onLeave = onLeave
  }

  get active(): HTMLVideoElement | null {
    return this.activeVideo
  }

  activate(video: HTMLVideoElement | null): void {
    if (this.activeVideo === video) return

    if (this.activeVideo !== null) {
      if (!this.activeVideo.paused) this.activeVideo.pause()
      this.onLeave()
    }

    this.activeVideo = video
    if (video === null) return

    if (video.preload === 'none') {
      video.preload = 'metadata'
      video.load()
    }
  }

  pause(): void {
    const video = this.activeVideo
    if (video === null) return

    if (!video.paused) video.pause()
    this.onLeave()
  }

  close(): void {
    this.pause()
    this.activeVideo = null
  }
}
