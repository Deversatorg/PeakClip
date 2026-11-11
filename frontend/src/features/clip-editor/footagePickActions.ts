import { FOOTAGE_DEFAULTS, type FootagePick } from '../../shared/media/footage'
import type { FootageCatalogController, FootageCatalogData } from './footageCatalogController'
import type { FootageSelectionSnapshot, FootageSelectionStore } from './footageSelectionStore'

/* Выбор вставки в карточке (порция 6.5б; раньше — legacy.js: pickFootage,
   footageAdded, changeFootagePosition, changeFootageValue, removeFootagePick,
   commitFootage, syncFootagePick, setFootageStatus, setFootageAddStatus,
   fillFootageGrid, footageCatalogShown).

   Выбор живёт в footageSelectionStore, библиотека — в контроллере каталога.
   Здесь — что следует из нажатия: какой ролик встал, что запомнить, что
   пересчитать. Подготовка ролика, его удаление и память между прогонами —
   порты страницы. */

type Card = HTMLElement
type Store = Pick<FootageSelectionStore, 'setPick' | 'updatePick' | 'setStatus'>
type Catalog = Pick<FootageCatalogController, 'load' | 'setUploadStatus' | 'setCategory'>

export interface FootagePickPorts {
  store: Store
  catalog: Catalog
  state(key: string): FootageSelectionSnapshot
  /** Библиотека роликов; fresh — перечитать с сервера. */
  loadCatalog(fresh?: boolean): Promise<FootageCatalogData>
  /** Карточка, открытая в окне под этим ключом. */
  openCard(key: string | undefined): Card | null
  /** Запомнить выбор карточки между перезагрузками. */
  save(card: Card): void
  syncCta(card: Card): void
  /** Кадр поверх плеера по выбору. */
  preview(card: Card): void
  /** Подготовить выбранный ролик (рабочая копия и предпросмотр). */
  prepare(card: Card): void
}

export function createFootagePickActions(ports: FootagePickPorts) {
  const { store, catalog } = ports
  const keyOf = (cardOrKey: Card | string | null | undefined): string | undefined =>
    typeof cardOrKey === 'string' ? cardOrKey : cardOrKey?.dataset.clipKey

  /* Библиотека вставки — у карточки с вертикалью, пока та в списке
     (CardFootagePanel рисует её вместе с панелью). */
  function shown(card: Card | null | undefined): boolean {
    return !!card?.isConnected && !!card.querySelector('.clip__foot-catalog-mount')
  }

  /* Блок выбранного ролика, отметки на плитках, сводку на кнопке вкладки и
     подпись о вшитом карточка рисует из хранилища сама; здесь — кадр поверх
     плеера по тому же состоянию. */
  function sync(card: Card): void {
    if (!card.querySelector('.clip__footpanel')) return
    ports.preview(card)
  }

  /* Выбор или раскладка изменились: сохранить и обновить главную кнопку —
     в файл теперь ляжет другой кадр. */
  function commit(card: Card): void {
    ports.save(card)
    ports.syncCta(card)
  }

  function setStatus(card: Card, text: string, kind?: string): void {
    if (!card.isConnected) return
    store.setStatus(card.dataset.clipKey as string, text ? { text, kind } : null)
  }

  function setAddStatus(cardOrKey: Card | string | null | undefined, text: string, kind?: string): void {
    const key = keyOf(cardOrKey)
    const card = ports.openCard(key)
    if (shown(card)) catalog.setUploadStatus(key as string, text ? { text, kind: kind as string } : null)
  }

  /* Библиотека: чипы разделов и сетка обложек. Чипы — фильтр, а не вкладки:
     «Все» показывает всё сразу, и плитка «Своё видео» в конце ведёт туда,
     где лежит раскрывашка с загрузкой. */
  function fillGrid(card: Card): Promise<void> | undefined {
    const panel = card.querySelector<HTMLElement>('.clip__footpanel')
    if (!panel || panel.dataset.vertical !== '1') return undefined
    if (!shown(card)) return undefined
    return catalog.load(card.dataset.clipKey as string)
  }

  async function pick(card: Card, id: string): Promise<void> {
    const data = await ports.loadCatalog().catch(() => null)
    const item = data && (data.items || []).find(entry => entry.id === id)
    if (!item) return
    const state = ports.state(card.dataset.clipKey as string)
    if (state.pick && state.pick.id === id) return
    // Новый ролик наследует раскладку прошлого: её уже подобрали под этот клип.
    // Начало — с нуля: у другого ролика оно своё.
    const keep = state.pick
      ? { position: state.pick.position, share: state.pick.share, focus: state.pick.focus,
          volume: state.pick.volume, scale: state.pick.scale } : {}
    store.setPick(card.dataset.clipKey as string, {
      ...FOOTAGE_DEFAULTS, ...keep, id: item.id, title: item.title, kind: item.kind,
      media_type: item.media_type || 'video',
      duration: Number(item.duration) || 60, ready: !!item.ready, start: 0,
      hasAudio: item.has_audio === false || item.media_type === 'image' ? false : undefined,
    } as FootagePick)
    commit(card)
    setStatus(card, '')
    sync(card)
    ports.prepare(card)
  }

  /* Новый свой ролик в библиотеке: показать раздел «Своё» и сразу поставить
     ролик во вставку — за этим его и добавляли. Пока сетка грузится, окно
     могло перейти на другую карточку того же ключа: тогда ещё раз. */
  async function added(cardOrKey: Card | string | null | undefined, item: { id?: string } | null | undefined): Promise<void> {
    const key = keyOf(cardOrKey)
    if (!key) return
    ports.loadCatalog(true)
    let card = ports.openCard(key)
    while (card) {
      if (shown(card)) catalog.setCategory(key, 'own')
      await fillGrid(card)
      const current = ports.openCard(key)
      if (current === card) break
      card = current
    }
    const current = ports.openCard(key)
    if (current && item?.id) pick(current, item.id)
  }

  function position(card: Card, where: string): void {
    const key = card.dataset.clipKey as string
    if (!ports.state(key).pick) return
    store.updatePick(key, { position: where === 'top' ? 'top' : 'bottom' } as Partial<FootagePick>)
    commit(card)
    sync(card)
  }

  function value(card: Card, name: string, next: unknown): void {
    const key = card.dataset.clipKey as string
    if (!ports.state(key).pick) return
    store.updatePick(key, { [name]: next } as Partial<FootagePick>)
    commit(card)
    sync(card)
  }

  function clear(card: Card): void {
    store.setPick(card.dataset.clipKey as string, null)
    commit(card)
    sync(card)
  }

  return { shown, sync, commit, setStatus, setAddStatus, fillGrid, pick, added, position, value, clear }
}

export type FootagePickActions = ReturnType<typeof createFootagePickActions>
