/* Текст названия в карточке (порция 6.4б; раньше — legacy.js:
   handleTitleInput и handleTitleKeydown). ClipHeader отдаёт сюда ввод и
   нажатия клавиш в поле названия.

   Карточки — узлы страницы (.clip), поле — .clip__title-input. Название
   хранит clipTitleStore страницы: здесь только то, что следует из правки. */

export interface TitleTextPorts {
  /** Вторая карточка того же момента (два топа): файл у пары один. */
  twins(card: HTMLElement): HTMLElement[]
  /** Название карточки, как его видит страница. */
  title(card: HTMLElement): string
  setTitle(card: HTMLElement, text: string): void
  /** Подтверждение «Скачать» выдавалось под конкретный текст. */
  syncCta(card: HTMLElement): void
  /** Наложение заголовка карточки снова на экране. */
  showOverlay(key: string): void
  /** Подпись плитки колоды. */
  syncTile(card: HTMLElement): void
  /** Вернуть заголовок на экран, если у карточки есть оформление. */
  reveal(card: HTMLElement): void
  /** Вшить название в видео этой карточки. */
  burn(card: HTMLElement): void
  /** «Название обновлено в превью…» на языке страницы. */
  appliedText(): string
}

type KeyEvent = Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'preventDefault'> & { target: EventTarget | null }

const isElement = (target: EventTarget | null): target is Element =>
  !!target && typeof (target as Element).closest === 'function'

export function createTitleTextActions(ports: TitleTextPorts) {
  const touch = (card: HTMLElement) => { card.dataset.touched = '1' }

  function input(target: EventTarget | null): void {
    const field = isElement(target) ? target.closest('.clip__title-input') : null
    if (!field) return
    const card = field.closest<HTMLElement>('.clip')
    if (!card) return
    // С этого момента карточка принадлежит человеку: пересобирать её на
    // очередном пополнении списка нельзя — вместе с DOM уедет и правка.
    touch(card)
    // Подтверждение выдавалось под конкретный текст. Текст изменился —
    // значит подтверждать нужно заново.
    ports.syncCta(card)
    // Текст наложения рисует ClipMedia из хранилища названий.
    const typed = ports.title(card)
    ports.showOverlay(card.dataset.clipKey as string)
    ports.syncTile(card)

    // Название уходит в файл, а файл у пары один. Оставить во второй карточке
    // прежний текст значит показать неправду и дать вшить не то.
    ports.twins(card).forEach(twin => {
      touch(twin)
      ports.setTitle(twin, typed)
      ports.syncCta(twin)
      ports.showOverlay(twin.dataset.clipKey as string)
      ports.syncTile(twin)
    })
  }

  /* Enter в текстовом поле — рефлекс «применить», и раньше он сразу запускал
     прожиг: перекодирование, которое перезаписывает mp4 на диске без пути
     назад. Вешать необратимое на рефлекс нельзя. Теперь Enter обновляет
     превью, а прожиг просит либо кнопку, либо осознанный Ctrl/Cmd+Enter. */
  function keydown(e: KeyEvent): void {
    if (e.key !== 'Enter' || !isElement(e.target) || !e.target.matches('.clip__title-input')) return
    e.preventDefault()
    const card = e.target.closest<HTMLElement>('.clip')
    if (!card) return

    if (e.ctrlKey || e.metaKey) {
      ports.burn(card)
      return
    }

    ports.reveal(card)
    const status = card.querySelector('.clip__title-status')
    if (status && !status.classList.contains('is-warn')) {
      status.textContent = ports.appliedText()
      status.className = 'clip__title-status'
    }
  }

  return { input, keydown }
}

export type TitleTextActions = ReturnType<typeof createTitleTextActions>
