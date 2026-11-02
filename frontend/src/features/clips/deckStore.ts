/* Колода клипов на главной (этап 5, порция 5.5б). legacy.js собирает модели
   плиток (renderClips) и кладёт их сюда; рисует ClipDeck. Поверх модели с
   сервера лежит то, что раньше legacy.js писал прямо в DOM плитки: имя после
   правки, отметки «вшито» и «заменяю», открытая плитка, подсветка после
   закрытия окна, куда вернуть фокус. Правило «тронутую плитку не
   пересобирать» больше не нужно: правки живут здесь и переживают новую модель. */

export interface TileMark { text: string; kind?: string; title?: string }

/** Модель плитки — clipTileModel в legacy.js. */
export interface TileModel {
  domKey: string
  serverKey: string
  hero: boolean
  vertical: boolean
  mainUrl: string
  fileId: string
  rank: number
  title: string
  eventTime: string
  duration: string
  secondsLabel: string
  sourceName: string
  marks: TileMark[]
  openLabel: string
  replaceLabel: string
  deleteLabel: string
  replaceTitle: string
  deleteTitle: string
  /** Шаблоны подписей и место — чтобы подпись шла за правленым именем. */
  labels: { rank: string; open: string; replace: string; delete: string }
}

export type DeckItem =
  | { kind: 'tile'; key: string; sig: string; model: TileModel }
  | { kind: 'pending'; key: string; sig: string; pending: { domKey: string; working: boolean; vertical: boolean; label: string } }
  | { kind: 'group'; group: { title: string; note: string } }
  | { kind: 'empty'; text: string }

export interface DeckPort {
  /** Плитки отрисованы: legacy.js ставит ленивую подгрузку кадров. */
  rendered?(): void
}

export interface DeckState {
  items: DeckItem[]
  orientation: 'v' | 'h' | null
  manage: boolean
  replace: boolean
  open: string | null
  titles: ReadonlyMap<string, string>
  burned: ReadonlyMap<string, string>
  replacing: { keys: ReadonlySet<string>; text: string }
  flash: string | null
  /** Запрос фокуса: ключ сервера и номер запроса (повтор того же ключа — новый запрос). */
  focus: { server: string; n: number } | null
}

const EMPTY: DeckState = {
  items: [], orientation: null, manage: false, replace: false, open: null,
  titles: new Map(), burned: new Map(), replacing: { keys: new Set(), text: '' }, flash: null, focus: null,
}

const FLASH_MS = 1200

export function createDeckStore() {
  let state = EMPTY
  let port: DeckPort | null = null
  let flashTimer: ReturnType<typeof setTimeout> | null = null
  const listeners = new Set<() => void>()
  const set = (patch: Partial<DeckState>) => {
    state = { ...state, ...patch }
    listeners.forEach(listener => listener())
  }
  return {
    getSnapshot: () => state,
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    setPort(next: DeckPort | null) { port = next },
    rendered() { port?.rendered?.() },
    /** Новая колода. Правки плиток, которых больше нет, забываются. */
    setItems(items: DeckItem[], orientation: 'v' | 'h' | null) {
      const live = new Set(items.flatMap(item => item.kind === 'tile' ? [item.key] : []))
      const keep = <V>(map: ReadonlyMap<string, V>) => new Map([...map].filter(([key]) => live.has(key)))
      set({ items, orientation, titles: keep(state.titles), burned: keep(state.burned) })
    },
    /** Новый прогон или другой аккаунт: пустая колода без старых правок. */
    clear() {
      if (flashTimer) clearTimeout(flashTimer)
      flashTimer = null
      state = { ...EMPTY, manage: state.manage, replace: state.replace }
      listeners.forEach(listener => listener())
    },
    setManage(manage: boolean, replace: boolean) {
      if (manage !== state.manage || replace !== state.replace) set({ manage, replace })
    },
    setOpen(key: string | null) { if (key !== state.open) set({ open: key }) },
    setTitle(key: string, title: string) {
      if (state.titles.get(key) === title) return
      set({ titles: new Map(state.titles).set(key, title) })
    },
    setBurned(key: string, text: string) {
      if (state.burned.has(key)) return
      set({ burned: new Map(state.burned).set(key, text) })
    },
    unsetBurned(key: string) {
      if (!state.burned.has(key)) return
      const burned = new Map(state.burned)
      burned.delete(key)
      set({ burned })
    },
    setReplacing(keys: ReadonlySet<string>, text: string) {
      const same = keys.size === state.replacing.keys.size && [...keys].every(key => state.replacing.keys.has(key))
        && (!keys.size || text === state.replacing.text)
      if (!same) set({ replacing: { keys: new Set(keys), text } })
    },
    flash(key: string | null) {
      if (!key) return
      if (flashTimer) clearTimeout(flashTimer)
      set({ flash: key })
      flashTimer = setTimeout(() => { flashTimer = null; if (state.flash === key) set({ flash: null }) }, FLASH_MS)
    },
    focus(serverKey: string | null | undefined) {
      if (!serverKey) return
      set({ focus: { server: serverKey, n: (state.focus?.n ?? 0) + 1 } })
    },
    /** Соседняя плитка (следующая, иначе предыдущая) — по ключу сервера. */
    neighbour(serverKey: string): string {
      const keys = state.items.flatMap(item => item.kind === 'tile' && item.model.serverKey ? [item.model.serverKey] : [])
      const at = keys.indexOf(serverKey)
      if (at < 0) return ''
      const rest = (key: string) => key !== serverKey
      return keys.slice(at + 1).find(rest) || keys.slice(0, at).reverse().find(rest) || ''
    },
  }
}

export type DeckStore = ReturnType<typeof createDeckStore>
export const deckStore = createDeckStore()

/** Подпись кнопки плитки — за текущим именем, а не за тем, что было при сборке модели. */
export function tileLabel(template: string, rank: string, title: string): string {
  return template.replace('{rank}', rank) + (title ? `. ${title}` : '')
}
