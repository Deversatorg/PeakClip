/* Вставка под клипом, вкладка «Вставка»: раскладка, сводка на кнопке вкладки и
   то, что уходит в прожиг.

   Только чистые функции — без DOM и глобалов. Выбор вставки, карточку клипа и
   тексты страницы читает legacy.js: footageSummary и footageForBurn там —
   тонкие обёртки с прежними именами. Подпись положения и признак «вертикальный
   клип» приходят сюда функциями: без выбора эти функции их не зовут, и ни
   перевод, ни карточка не читаются — как читали, пока всё считалось в одном
   месте. */

import type { FootagePick, FootagePosition } from '../../shared/media/footage'

/** Вставка в запросе прожига (поле footage у /api/clips/rerender-title). */
export interface FootageBurn {
  id: string
  position: FootagePosition
  share: number
  focus: number
  start: number
  volume: number
  scale: number
}

/**
 * Раскладка одной строкой: по ней видно, совпадает ли выбор с тем, что уже
 * вшито в файл.
 */
export function footageLayoutKey(pick: FootagePick): string {
  const scale = Number(pick.scale) || 1
  // Масштаб 100% в строку не пишется: отметки «вшито», сделанные до появления
  // масштаба, остаются верными.
  return [
    pick.id,
    pick.position,
    Number(pick.share).toFixed(2),
    Number(pick.focus).toFixed(2),
    Number(pick.start).toFixed(1),
    Number(pick.volume).toFixed(2),
  ]
    .concat(Math.abs(scale - 1) > 0.001 ? [scale.toFixed(2)] : [])
    .join('|')
}

/**
 * Сводка на кнопке вкладки: ролик, положение и доля кадра. Без вставки кнопка
 * чистая — пустая строка. label — подпись положения на языке страницы.
 */
export function footageSummary(
  pick: FootagePick | null | undefined,
  label: (position: FootagePosition) => string,
): string {
  if (!pick) return ''
  return `${pick.title} · ${label(pick.position).toLowerCase()} ${Math.round(pick.share * 100)}%`
}

/**
 * Что уходит в прожиг: выбранный ролик и раскладка. null — кадр как есть.
 * Вставка ложится только на вертикальную версию: isVertical спрашивается,
 * лишь когда выбор есть.
 */
export function footageForBurn(
  pick: FootagePick | null | undefined,
  isVertical: () => boolean,
): FootageBurn | null {
  if (!pick || !isVertical()) return null
  return {
    id: pick.id,
    position: pick.position === 'top' ? 'top' : 'bottom',
    share: Number(pick.share),
    focus: Number(pick.focus),
    start: Number(pick.start) || 0,
    volume: Number(pick.volume) || 0,
    scale: Number(pick.scale) || 1,
  }
}
