/* Границы ручки «Держится в кадре» панели заголовка (порция 5.6.5а, раньше
   titleDurationBounds и knobBounds в legacy.js).

   Потолок — длина самого клипа: заголовок может провисеть весь ролик. Длина
   неизвестна — прежние 8 с. Шаг ползунка 0.5, поэтому длина округляется
   вверх; лишнюю долю секунды сервер срежет по концу клипа. Пределы ручки
   задают метаданные стилей (bounds.duration), без них — 0.5…8. */

interface Bound { min?: number, max?: number }

export function titleDurationBounds(meta: unknown, clipSeconds: unknown): { min: number, max: number } {
  const bounds = meta && (meta as { bounds?: unknown }).bounds
  const own = ((bounds && (bounds as Record<string, unknown>).duration) || {}) as Bound
  const min = own.min !== undefined ? own.min : 0.5
  const ceiling = own.max !== undefined ? own.max : 8
  const length = Number(clipSeconds)
  const max = Number.isFinite(length) && length > min
    ? Math.min(ceiling, Math.ceil(length * 2) / 2)
    : Math.min(ceiling, 8)
  return { min, max }
}
