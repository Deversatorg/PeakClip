/* Вставка под клипом: что браузер помнит про неё между перезагрузками.

   Выбор переживает перезагрузку и открытие клипа из истории, как трек во
   «Музыке». Вместе с ним хранится, что уже вшито в файл: без этого после
   перезагрузки предпросмотр лёг бы поверх готового сплита.

   Здесь — ключ записи и её чтение из памяти браузера. Запись в память
   (storeFootage) пока остаётся в legacy.js; состояние страницы хранит
   FootageSelectionStore. Память сюда передаётся аргументом, глобалов тут нет. */

import { FOOTAGE_DEFAULTS, type FootagePick } from '../media/footage'

/** Что хранится про вставку одного клипа. */
export interface FootageState {
  /** Выбранный ролик и раскладка; null — вставки нет. */
  pick: FootagePick | null
  /** Раскладка одной строкой (footageLayoutKey), которая уже вшита в файл; null — ничего. */
  burned: string | null
}

/** Откуда читается память: у localStorage есть getItem, больше ничего не нужно. */
export interface MemoryReader {
  getItem(key: string): string | null
}

/**
 * Ключ записи в памяти браузера: по прогону и кандидату, а пока их нет у
 * карточки — по ключу карточки. Записи уже лежат у людей в localStorage, и
 * очистка истории находит их по тому же образцу (pages/profile/historyView.js,
 * storedKeysFor: peakclip:footage:<прогон>:<кандидат>), поэтому формат менять
 * нельзя.
 */
export function footageStoreKey(
  runId: string | null | undefined,
  candidate: string | null | undefined,
  domKey: string,
): string {
  return `peakclip:footage:${runId || ''}:${candidate || domKey}`
}

/**
 * Состояние вставки клипа из памяти браузера. Записи нет или лежит не объект —
 * null. Недостающие поля выбора берутся из умолчаний; выбор без id (это не
 * ролик) считается отсутствующим, отметка «вшито» — только строка.
 *
 * Бросает, если память недоступна (приватный режим) или записан не JSON:
 * вызывающий ловит и живёт без памяти. Порядок прежний: сначала memory.getItem,
 * потом ключ — у недоступной памяти ключ не собирается.
 */
export function readFootageState(
  memory: MemoryReader,
  runId: string | null | undefined,
  candidate: string | null | undefined,
  domKey: string,
): FootageState | null {
  const raw = memory.getItem(footageStoreKey(runId, candidate, domKey))
  const saved: unknown = JSON.parse(raw || 'null')
  if (!saved || typeof saved !== 'object') return null
  const { pick, burned } = saved as { pick?: Partial<FootagePick> | null; burned?: unknown }
  return {
    pick: pick && pick.id ? ({ ...FOOTAGE_DEFAULTS, ...pick } as FootagePick) : null,
    burned: typeof burned === 'string' ? burned : null,
  }
}
