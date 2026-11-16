import type { EditorSession } from './editorSessionState'

/* Сцена — окно с одной карточкой крупно (порция 6.2).

   Карточки лежат в #clipsList все сразу, и все, кроме открытой, помечены
   hidden. Это не «список, из которого вынимают», а «стопка, в которой видна
   верхняя»: переносить <video> по дереву нельзя — браузер на этом перезапускает
   буфер, а вместе с ним и воспроизведение.

   Какая карточка открыта и в каком порядке листать — у сессии окна. Здесь —
   то, что из этого следует для страницы: видимость карточек, имя окна для
   читалки, плеер и субтитры открытой карточки, подсветка плитки после
   закрытия. Долгие операции (прожиг, удаление, дорезка) закрытие окна не
   трогает: они принадлежат странице, а не окну. */

export interface StageCard {
  hidden: boolean
  dataset: DOMStringMap
  querySelector(selector: string): Element | null
}

export interface StageDialog {
  open: boolean
  showModal?: () => void
  close?: () => void
  setAttribute(name: string, value: string): void
  removeAttribute(name: string): void
  querySelector(selector: string): { scrollTop: number } | null
}

export interface StagePorts {
  session: EditorSession
  dialog(): StageDialog | null
  card(key: string | null): StageCard | null
  cards(): Iterable<StageCard>
  /** Имя окна читалке: место в топе и название открытого клипа. */
  label(card: StageCard): string
  deck: { setOpen(key: string | null): void; flash(key: string | null): void }
  media: { activate(player: Element | null): void; close(): void }
  subtitles: { apply(card: StageCard): void; close(): void }
  /** Открытая вкладка одна на окно: карточка показывает ту, на которой человек остановился. */
  tabOpened(card: StageCard, tab: string | null): void
  /** «Отменить» живёт в окне, пока оно открыто, и возвращается в body после. */
  placeToasts(): void
  syncOpsMarks(): void
  closeDownloadMenus(): void
}

export function createStageController(ports: StagePorts) {
  const { session } = ports
  const openKey = (): string | null => session.getSnapshot().selectedKey

  function sync(): void {
    const dialog = ports.dialog()
    if (!dialog) return
    const key = openKey()
    for (const card of ports.cards()) card.hidden = card.dataset.clipKey !== key
    ports.deck.setOpen(key)
    // Прогон мог отдать последний клип, пока окно открыто на предпоследнем:
    // счётчик и имя окна обязаны догнать.
    const card = ports.card(key)
    if (card) dialog.setAttribute('aria-label', ports.label(card))
    else dialog.removeAttribute('aria-label')
    ports.syncOpsMarks()
    if (dialog.open && !card) close()
  }

  function open(key: string): void {
    const dialog = ports.dialog()
    const card = ports.card(key)
    if (!dialog || !card) return
    session.open(key)
    ports.tabOpened(card, session.getSnapshot().tab)
    sync()
    // showModal даёт ловушку фокуса, Esc и inert для фона даром. Без него
    // (браузер старше <dialog>) окно открывается обычным блоком под деком.
    if (!dialog.open) {
      if (typeof dialog.showModal === 'function') dialog.showModal()
      else dialog.setAttribute('open', '')
    }
    ports.placeToasts()
    // Кадр карточки до этого не запрашивался: внутри закрытого окна она на
    // экране не появляется, и наблюдатель до неё не доходит.
    ports.media.activate(card.querySelector('.clip__player'))
    ports.subtitles.apply(card)
    const body = dialog.querySelector('.clips')
    if (body) body.scrollTop = 0
  }

  /* Esc закрывает <dialog> сам, кнопка — через close(). Уборка живёт в
     обработчике close (release), здесь только просьба закрыться. */
  function close(): void {
    const dialog = ports.dialog()
    if (!dialog) return
    if (dialog.open && typeof dialog.close === 'function') dialog.close()
    else { dialog.removeAttribute('open'); release() }
  }

  function release(): void {
    ports.media.close()
    ports.subtitles.close()
    // Меню «Скачать» живёт, пока окно открыто.
    ports.closeDownloadMenus()
    ports.placeToasts()
    // В деке на двадцать плиток вернувшийся взгляд теряет место, откуда ушёл:
    // плитка закрытого клипа подсвечивается.
    const closed = openKey()
    session.close()
    sync()
    ports.deck.flash(closed)
  }

  /** Page teardown releases only its media; deck and dialog may already belong to a newer page. */
  function dispose(): void {
    ports.media.close()
  }

  function step(delta: number): void {
    const keys = session.getSnapshot().clipKeys
    if (keys.length < 2) return
    const at = keys.indexOf(openKey() as string)
    if (at < 0) return
    const next = keys[(at + delta + keys.length) % keys.length]
    if (next !== undefined) open(next)
  }

  /** Карточка, которую окно показывает сейчас; null, если окно закрыто. */
  function current(): StageCard | null {
    const dialog = ports.dialog()
    return dialog && dialog.open ? ports.card(openKey()) : null
  }

  /* Открытый клип удаляют (6.3г): окно уступает место следующему по кругу
     клипу с другим ключом сервера, а если такого нет — закрывается:
     показывать в нём больше нечего. Удаление чужого клипа окно не трогает. */
  function leave(serverKey: string): void {
    const card = current()
    if (!card || card.dataset.serverKey !== serverKey) return
    const keys = session.getSnapshot().clipKeys
    const at = keys.indexOf(openKey() as string)
    const order = keys.slice(at + 1).concat(keys.slice(0, at))
    const next = order.find(key => {
      const other = ports.card(key)
      return other && other.dataset.serverKey !== serverKey
    })
    if (next) open(next)
    else close()
  }

  return { open, close, release, dispose, step, sync, current, leave }
}

export type StageController = ReturnType<typeof createStageController>
