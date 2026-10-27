/** Owns the per-card chart/search state behind MusicCatalog. DOM and rendering
 * stay with the caller so this controller can be migrated independently. */

export interface MusicCatalogTrack {
  id: string
  [key: string]: unknown
}

export interface MusicCatalogData {
  tracks?: MusicCatalogTrack[]
  burn?: boolean
  full?: boolean
  updatedAt?: number | null
  stale?: boolean
  [key: string]: unknown
}

export interface MusicCatalogState {
  query: string
  tracks: MusicCatalogTrack[]
  loadedQuery: string | null
  filled: boolean
  loading: boolean
  error: 'search' | 'chart' | null
  heading: string
  source: MusicCatalogData | null
  showAll: boolean
}

export interface MusicCatalogControllerOptions {
  fetchTrends: () => Promise<MusicCatalogData>
  search: (query: string) => Promise<MusicCatalogData>
  onTracks?: (tracks: MusicCatalogTrack[]) => void
  onSyncSelection?: (key: string) => void
  onFlags?: (flags: { burn: boolean; full: boolean }) => void
  chartHeading?: () => string
  searchHeading?: (count: number) => string
}

function emptyState(): MusicCatalogState {
  return {
    query: '', tracks: [], loadedQuery: null, filled: false,
    loading: true, error: null, heading: '', source: null, showAll: false,
  }
}

/** Request deduplication and per-card state for the legacy music catalog. */
export class MusicCatalogController {
  private readonly cards = new Map<string, MusicCatalogState>()
  private readonly snapshots = new Map<string, Readonly<MusicCatalogState>>()
  private readonly listeners = new Map<string, Set<() => void>>()
  private readonly searchRequests = new Map<string, Promise<MusicCatalogData>>()
  private trendsRequest: Promise<MusicCatalogData> | null = null
  private readonly options: MusicCatalogControllerOptions

  constructor(options: MusicCatalogControllerOptions) {
    this.options = options
  }

  getState(key: string): Readonly<MusicCatalogState> | undefined {
    return this.snapshots.get(key)
  }

  getSnapshot = (key: string): Readonly<MusicCatalogState> | undefined => this.snapshots.get(key)

  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (group?.size === 0) this.listeners.delete(key)
    }
  }

  ensure(key: string): Readonly<MusicCatalogState> {
    let state = this.cards.get(key)
    if (!state) {
      state = emptyState()
      this.cards.set(key, state)
      this.snapshots.set(key, { ...state })
    }
    return state
  }

  setQuery(key: string, query: string): Readonly<MusicCatalogState> {
    const state = this.mutableState(key)
    state.query = query
    state.showAll = false
    this.emit(key, state)
    return state
  }

  /** Load the chart or query results. A newer query or disposed card makes an
   * older response inert. `showAll` only changes presentation of cached chart
   * results and therefore does not force another request. */
  async fill(key: string, showAll = false): Promise<void> {
    const state = this.cards.get(key)
    if (!state) return
    const query = state.query.trim()
    const searching = query.length >= 2
    if (showAll) state.showAll = true
    if (state.filled && state.loadedQuery === query) {
      this.emit(key, state)
      this.options.onSyncSelection?.(key)
      return
    }

    state.loading = true
    state.error = null
    this.emit(key, state)

    let data: MusicCatalogData
    try {
      data = searching ? await this.searchResults(query) : await this.loadTrends()
    } catch {
      if (!this.isCurrent(key, state, query)) return
      state.loading = false
      state.error = searching ? 'search' : 'chart'
      this.emit(key, state)
      return
    }
    if (!this.isCurrent(key, state, query)) return

    state.tracks = data.tracks || []
    state.loading = false
    state.error = null
    state.filled = true
    state.loadedQuery = query
    state.source = data
    state.heading = searching
      ? (this.options.searchHeading?.(state.tracks.length) ?? `Found: ${state.tracks.length}`)
      : (this.options.chartHeading?.() ?? 'Popular now')
    this.options.onTracks?.(state.tracks)
    this.emit(key, state)
    this.options.onSyncSelection?.(key)
  }

  dispose(key: string): void {
    this.cards.delete(key)
    this.snapshots.delete(key)
    this.notify(key)
  }

  disposeAll(): void {
    this.cards.clear()
    this.snapshots.clear()
    for (const key of this.listeners.keys()) this.notify(key)
  }

  private mutableState(key: string): MusicCatalogState {
    let state = this.cards.get(key)
    if (!state) {
      state = emptyState()
      this.cards.set(key, state)
      this.snapshots.set(key, { ...state })
    }
    return state
  }

  private emit(key: string, state: MusicCatalogState): void {
    this.snapshots.set(key, { ...state })
    this.notify(key)
  }

  private notify(key: string): void {
    for (const listener of this.listeners.get(key) || []) listener()
  }

  private isCurrent(key: string, state: MusicCatalogState, query: string): boolean {
    return this.cards.get(key) === state && state.query.trim() === query
  }

  loadTrends(): Promise<MusicCatalogData> {
    if (!this.trendsRequest) {
      this.trendsRequest = this.options.fetchTrends()
        .then(data => {
          // Legacy updates these capability flags whenever the shared trend
          // request resolves, even when a card was removed in the meantime.
          this.options.onFlags?.({ burn: !!data.burn, full: !!data.full })
          return data
        })
        .catch(error => {
          this.trendsRequest = null
          throw error
        })
    }
    return this.trendsRequest
  }

  private searchResults(query: string): Promise<MusicCatalogData> {
    const key = query.toLowerCase()
    if (!this.searchRequests.has(key)) {
      this.searchRequests.set(key, this.options.search(query).catch(error => {
        this.searchRequests.delete(key)
        throw error
      }))
    }
    return this.searchRequests.get(key)!
  }
}
