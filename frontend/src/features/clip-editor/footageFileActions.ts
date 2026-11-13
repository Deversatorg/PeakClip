import { footageCleanUrl, type FootagePick } from '../../shared/media/footage'
import { footageLayoutKey } from './footageLayout'
import type { FootagePrepareReply } from '../../shared/api/footageRequests'
import { isWorkRefusalCode, workRefusalMessage } from '../../shared/workRefusal'
import type { FootageCatalogData } from './footageCatalogController'
import type { FootageSelectionSnapshot, FootageSelectionStore } from './footageSelectionStore'

/* Ролик вставки и файл карточки (порция 6.5б-2; раньше — legacy.js:
   prepareFootage, deleteFootage, settleFootage, cleanSourceUrl).

   Подготовка ролика, удаление своего ролика, что вшито после прожига и
   откуда брать чистый мастер для предпросмотра. Выбор и его отметки — в
   footagePickActions, память выбора между прогонами — порт страницы. */

type Card = HTMLElement
type Tr = unknown
type Store = Pick<FootageSelectionStore, 'setPick' | 'updatePick' | 'setBurned'>

export interface FootageFilePorts {
  /** Server preparation/deletion may finish after the page leaves; its UI effects may not. */
  alive?(): boolean
  store: Store
  state(key: string): FootageSelectionSnapshot
  loadCatalog(fresh?: boolean): Promise<FootageCatalogData>
  /** Запомнить выбор карточки между перезагрузками. */
  save(card: Card): void
  /** Запомнить и пересчитать «Скачать». */
  commit(card: Card): void
  /** Кадр поверх плеера по выбору. */
  sync(card: Card): void
  preview(card: Card): void
  colorPreview(card: Card): void
  setStatus(card: Card, text: string, kind?: string): void
  setAddStatus(card: Card, text: string, kind?: string): void
  fillGrid(card: Card): Promise<void> | undefined
  /** Все карточки страницы: удалённый ролик мог стоять у любой. */
  cards(): Iterable<Card>
  prepareItem(id: string): Promise<FootagePrepareReply>
  deleteItem(id: string): Promise<{ ok: boolean; detail?: unknown }>
  fileLinks(card: Card): { wideUrl?: string; verticalUrl?: string } | null | undefined
  validUrl(url: unknown): boolean
  activeVersion(key: string): string | null | undefined
  language(): Tr
  t(tr: Tr, key: string, fallback: string): string
}

export function createFootageFileActions(ports: FootageFilePorts) {
  const { store } = ports
  const alive = ports.alive ?? (() => true)

  /* Рабочая копия и копия для предпросмотра. Свой ролик готов с загрузки,
     пресет готовится при первом выборе: у 4K это до минуты, дальше мгновенно. */
  async function prepare(card: Card): Promise<void> {
    if (!alive()) return
    const key = card.dataset.clipKey as string
    const pick = ports.state(key).pick
    if (!pick) return
    if (pick.ready) { ports.preview(card); return }
    const tr = ports.language()
    const id = pick.id
    ports.setStatus(card, ports.t(tr, 'js_foot_preparing', 'Готовлю ролик: у 4K это до минуты…'), 'busy')
    try {
      const reply = await ports.prepareItem(id)
      if (reply.kind !== 'ready') throw Object.assign(new Error('prepare failed'), { detail: reply.detail })
      const current = ports.state(key).pick
      if (!alive() || !card.isConnected || !current || current.id !== id) return   // пока ждали, выбрали другой ролик
      const duration = Number(reply.duration) || current.duration || 60
      store.updatePick(key, {
        ready: true, duration, hasAudio: reply.hasAudio,
        start: Math.min(Number(current.start) || 0, Math.max(0, duration - 1)),
      } as Partial<FootagePick>)
      ports.save(card)
      const catalog = await ports.loadCatalog().catch(() => null)
      if (!alive()) return
      const item = catalog && (catalog.items || []).find(entry => entry.id === id)
      if (item) { item.ready = true; item.duration = duration }
      ports.setStatus(card, '')
      ports.sync(card)
    } catch (err) {
      const current = ports.state(key).pick
      if (alive() && card.isConnected && current && current.id === id) {
        // Пауза и занятые ролики (P e736932) объясняются; прочее — общим текстом.
        const detail = (err as { detail?: unknown } | null)?.detail
        ports.setStatus(card, isWorkRefusalCode(detail)
          ? workRefusalMessage(detail, (k, f) => ports.t(tr, k, f), '')
          : ports.t(tr, 'js_foot_prepare_err', 'Не удалось подготовить ролик. Выберите другой или повторите позже.'), 'error')
      }
    }
  }

  /* Подтверждение удаления живёт в React-плитке; здесь остаётся запрос и
     синхронизация всех карточек, где был выбран этот ролик. */
  async function remove(card: Card, id: string): Promise<boolean> {
    if (!alive()) return false
    const tr = ports.language()
    const deleted = await ports.deleteItem(id)
    if (!alive()) return false
    if (!deleted.ok) {
      // P 5e1a19d: файл в обработке клипа — так и сказать.
      ports.setAddStatus(card, workRefusalMessage(isWorkRefusalCode(deleted.detail) ? deleted.detail : null,
        (k, f) => ports.t(tr, k, f), ports.t(tr, 'js_foot_delete_err', 'Не удалось удалить файл. Повторите позже.')), 'error')
      return false
    }
    // Ролик мог стоять во вставке — и у этого клипа, и у других открытых.
    for (const other of ports.cards()) {
      const state = ports.state(other.dataset.clipKey as string)
      if (state.pick && state.pick.id === id) {
        store.setPick(other.dataset.clipKey as string, null)
        ports.commit(other)
        ports.sync(other)
      }
    }
    ports.loadCatalog(true)
    await ports.fillGrid(card)
    return true
  }

  /* После прожига и возврата: что теперь вшито в файл. Плеер к этому моменту
     уже показывает новый файл, так что предпросмотр поверх него снимается. */
  function settle(card: Card, data: { restored?: unknown; footage?: unknown }): void {
    const player = card.querySelector<HTMLElement>('.clip__player')
    if (player) {
      delete player.dataset.footBase
      ports.colorPreview(card)
    }
    const key = card.dataset.clipKey as string
    const state = ports.state(key)
    if (data.restored) store.setBurned(key, null)
    else if ('footage' in data) store.setBurned(key,
      data.footage && state.pick ? footageLayoutKey(state.pick) : null)
    ports.save(card)
    ports.sync(card)
  }

  /* Чистый мастер того, что играет плеер карточки. Локально — сосед файла;
     в сервисе мастер лежит на диске сервера, а не в хранилище, и его отдаёт
     GET /api/clips/source (тот же, что «Скачать исходник»; отвечает и на
     Range, так что плеер перематывает). Версия в адресе — чтобы после смены
     кадра браузер не показал мастер прежней версии из кэша. */
  function cleanSourceUrl(card: Card | null | undefined, player: Element): string {
    const local = footageCleanUrl(player.getAttribute('src') || '')
    if (local) return local
    const input = card && card.querySelector('.clip__title-input')
    if (!card || !input) return ''
    const links = ports.fileLinks(card)
    const vertical = card.classList.contains('clip--v') && ports.validUrl(links?.verticalUrl)
    let clip = vertical ? links?.verticalUrl : links?.wideUrl
    if (!ports.validUrl(clip)) return ''
    try {
      clip = decodeURI(clip as string)
    } catch {
      // ссылка уже в обычном виде
    }
    return '/api/clips/source?' + new URLSearchParams({
      clip: clip as string, target: vertical ? 'vertical' : 'horizontal',
      v: ports.activeVersion(card.dataset.clipKey as string) || '',
    }).toString()
  }

  return { prepare, remove, settle, cleanSourceUrl }
}

export type FootageFileActions = ReturnType<typeof createFootageFileActions>
