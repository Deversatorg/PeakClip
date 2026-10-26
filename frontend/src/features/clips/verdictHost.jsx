import { createElement } from 'react'
import VerdictFacts from './VerdictFacts'
import { clearInto, renderInto } from './nodeRoot'

/** Итог прогона в узле #clipsVerdict формы; пустой итог — пустой узел. */
export function renderVerdictFacts(box, facts) {
  if (facts.length) renderInto(box, createElement(VerdictFacts, { facts }))
  else clearInto(box)
}
