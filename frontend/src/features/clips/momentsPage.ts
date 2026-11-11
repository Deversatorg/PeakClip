/* Вид панели «Выбрать момент»: открытый список и возможные цели замены.
   Источник списка и текущий набор остаются у провайдера страницы. */

import type { FreeMoment } from '../../shared/api/moments'
import { clipServerKey, type ClipKeys } from './clipRules'
import { momentRows } from './moments'

interface ChoiceClip extends ClipKeys { title?: string }
type Say = (key: string, fallback: string) => string

export function replaceChoicesPage(clips: readonly ChoiceClip[], ports: {
  hidden(clip: ChoiceClip): boolean
  replacingTargets(): Set<string>
}) {
  const busy = ports.replacingTargets()
  return clips.filter(c => !ports.hidden(c))
    .map((c, i) => ({ key: clipServerKey(c), label: `${i + 1}. ${c.title || c.clip || ''}` }))
    .filter(choice => choice.key && !busy.has(choice.key))
}

export function momentListViewPage(list: readonly FreeMoment[], ports: {
  say: Say
  clock(value: unknown): string
  replaceAllowed(): boolean
  replaceChoices(): ReturnType<typeof replaceChoicesPage>
}) {
  const { say } = ports
  return {
    kind: 'list' as const,
    rows: momentRows(list, { say, clock: ports.clock }),
    choices: ports.replaceAllowed() ? ports.replaceChoices() : null,
    labels: {
      title: say('js_moments_title', 'Свободные моменты'),
      close: say('js_moments_close', 'Закрыть'),
      empty: say('js_moments_empty',
        'Свободных моментов не осталось. «+ Ещё клип» поищет новые — они будут слабее.'),
      note: say('js_moments_note',
        'Моменты прогона, которых нет в наборе, — от сильных к слабым. Клип режется около минуты.'),
      add: say('js_moment_add', 'Добавить'),
      replace: say('js_moment_replace', 'Заменить'),
      target: say('js_moment_target', 'Какой клип заменить'),
      instead: say('js_moment_instead', 'Поставить вместо…'),
    },
  }
}
