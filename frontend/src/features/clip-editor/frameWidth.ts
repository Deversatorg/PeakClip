/* Кегль превью заголовка ведётся от РЕАЛЬНОЙ ширины плеера: в кадре он тоже
   задан долей ширины (порция 5.6.4, раньше watchFrameWidth в legacy.js).
   Плеер вертикального клипа получает ширину из своей пропорции и уже
   отрисованной высоты, поэтому до загрузки метаданных ширины может не быть —
   тогда кегль не трогаем и работает запасное значение из CSS. Скрытая
   карточка ширины не имеет: её измерят, когда окно её покажет. */

export function frameWidthOf(player: Element | null, box: Element | null): number | null {
  const width = (player && player.getBoundingClientRect().width)
    || (box && box.getBoundingClientRect().width) || 0
  return width > 1 ? width : null
}

/** Меряет сразу и следит за коробкой и плеером; onWidth — только на смену
 * ширины в целых пикселях, иначе собственная правка кегля могла бы вызвать
 * наблюдателя по кругу. Возвращает отписку. */
export function watchFrameWidth(box: Element, player: Element | null, onWidth: (width: number) => void,
  Observer: typeof ResizeObserver | undefined = globalThis.ResizeObserver): () => void {
  let last: number | null = null
  const measure = () => {
    const width = frameWidthOf(player, box)
    if (!width || Math.round(width) === last) return
    last = Math.round(width)
    onWidth(width)
  }
  measure()
  if (!Observer) return () => {}
  const observer = new Observer(measure)
  observer.observe(box)
  if (player) observer.observe(player)
  return () => observer.disconnect()
}
