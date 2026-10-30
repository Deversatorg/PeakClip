export interface FootageCatalogItem {
  id: string
  title: string
  category?: string
  kind?: string
  [key: string]: unknown
}

export interface FootageCatalogData {
  items?: FootageCatalogItem[]
  links?: boolean
  upload_mb?: number
  /** P 55ecc73: сколько своих файлов и сколько суток они живут. */
  own_limit?: number
  own_retention_days?: number
  [key: string]: unknown
}

export interface FootageCatalogState {
  category: string
  items: FootageCatalogItem[]
  loading: boolean
  error: boolean
  data: FootageCatalogData | null
  uploadOpen: boolean
  uploadStatus: { text: string; kind: string } | null
}

export interface FootageCatalogControllerOptions {
  fetchCatalog: () => Promise<FootageCatalogData>
  onLoaded?: (key: string, data: FootageCatalogData) => void
}

function initialState(): FootageCatalogState {
  return {
    category: 'all', items: [], loading: true, error: false,
    data: null, uploadOpen: false, uploadStatus: null,
  }
}

/** Owns shared catalog requests and the per-card catalog presentation state. */
export class FootageCatalogController {
  private readonly cards = new Map<string, FootageCatalogState>()
  private readonly snapshots = new Map<string, Readonly<FootageCatalogState>>()
  private readonly listeners = new Map<string, Set<() => void>>()
  private readonly pending = new Map<string, Promise<FootageCatalogData>>()
  private readonly options: FootageCatalogControllerOptions
  private catalogRequest: Promise<FootageCatalogData> | null = null

  constructor(options: FootageCatalogControllerOptions) {
    this.options = options
  }

  ensure(key: string): Readonly<FootageCatalogState> {
    let state = this.cards.get(key)
    if (!state) {
      state = initialState()
      this.cards.set(key, state)
      this.emit(key, state)
    }
    return this.snapshots.get(key)!
  }

  getSnapshot = (key: string): Readonly<FootageCatalogState> | undefined => this.snapshots.get(key)

  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (group?.size === 0) this.listeners.delete(key)
    }
  }

  /** Shared in-flight/result cache. Rejections are forgotten so callers can retry. */
  loadCatalog(fresh = false): Promise<FootageCatalogData> {
    if (fresh || !this.catalogRequest) {
      const request = this.options.fetchCatalog()
      const wrapped = request.catch(error => {
        if (this.catalogRequest === wrapped) this.catalogRequest = null
        throw error
      })
      this.catalogRequest = wrapped
    }
    return this.catalogRequest
  }

  async load(key: string): Promise<void> {
    const state = this.mutableState(key)
    const request = this.loadCatalog()
    this.pending.set(key, request)
    state.loading = state.items.length === 0
    state.error = false
    this.emit(key, state)

    let data: FootageCatalogData
    try {
      data = await request
    } catch {
      if (this.cards.get(key) !== state || this.pending.get(key) !== request) return
      state.loading = false
      state.error = true
      this.emit(key, state)
      return
    }
    if (this.cards.get(key) !== state || this.pending.get(key) !== request) return
    state.data = data
    state.items = data.items || []
    state.loading = false
    state.error = false
    if (state.category === 'own' && !state.items.some(item => item.category === 'own')) state.uploadOpen = true
    this.options.onLoaded?.(key, data)
    this.emit(key, state)
  }

  setCategory(key: string, category: string): void {
    const state = this.mutableState(key)
    state.category = category
    if (category === 'own' && state.data && !state.items.some(item => item.category === 'own')) state.uploadOpen = true
    this.emit(key, state)
  }

  setUploadOpen(key: string, open: boolean): void {
    const state = this.mutableState(key)
    state.uploadOpen = open
    this.emit(key, state)
  }

  setUploadStatus(key: string, status: { text: string; kind: string } | null): void {
    const state = this.mutableState(key)
    state.uploadStatus = status
    this.emit(key, state)
  }

  showOwn(key: string): void {
    const state = this.mutableState(key)
    state.category = 'own'
    state.uploadOpen = true
    this.emit(key, state)
  }

  dispose(key: string): void {
    this.cards.delete(key)
    this.snapshots.delete(key)
    this.pending.delete(key)
    this.notify(key)
  }

  private mutableState(key: string): FootageCatalogState {
    this.ensure(key)
    return this.cards.get(key)!
  }

  private emit(key: string, state: FootageCatalogState): void {
    const items = Object.freeze(state.items.map(item => Object.freeze({ ...item }))) as unknown as FootageCatalogItem[]
    const data = state.data && Object.freeze({
      ...state.data,
      ...(state.data.items ? { items: Object.freeze(state.data.items.map(item => Object.freeze({ ...item }))) } : {}),
    }) as FootageCatalogData
    this.snapshots.set(key, Object.freeze({
      ...state, items, data,
      uploadStatus: state.uploadStatus && Object.freeze({ ...state.uploadStatus }),
    }))
    this.notify(key)
  }

  private notify(key: string): void {
    for (const listener of this.listeners.get(key) || []) listener()
  }
}
