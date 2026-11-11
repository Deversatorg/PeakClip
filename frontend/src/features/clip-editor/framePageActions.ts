import { pickColorGrade } from '../../colorGrade'
import type { ColorGradeStore } from './colorGradeStore'
import type { FramingActionDeps } from './framingActions'
import type * as framingStore from './framingStore'

/* Порты кадрирования принадлежат странице: контроллер долгого запроса остаётся
   у провайдера, а выбранный цвет и текущий прогон читаются в момент запроса. */
export function createFramePagePorts(
  deps: Omit<FramingActionDeps, 'colorGrade'> & { grades: Pick<ColorGradeStore, 'get'> },
): FramingActionDeps {
  const { grades, ...ports } = deps
  return { ...ports, colorGrade: key => pickColorGrade(grades.get(key)) }
}

export function ensureFrameState(
  store: Pick<typeof framingStore, 'ensure'>,
  key: string,
  clip: framingStore.FramingClip | null = null,
) {
  return store.ensure(key, clip)
}

export function applyFrameResult(
  actions: { apply: (card: HTMLElement, data: Record<string, unknown>, title: string,
    tr: Record<string, string>) => void },
  card: HTMLElement,
  data: Record<string, unknown>,
  title: string,
  tr: Record<string, string>,
): void {
  actions.apply(card, data, title, tr)
}
