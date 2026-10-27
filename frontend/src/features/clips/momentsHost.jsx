import { createElement } from 'react'
import MomentsPanel from './MomentsPanel'
import { clearInto, renderInto } from './nodeRoot'

/** Панель «Свободные моменты» в узле #clipMoments формы. */
export function renderMomentsPanel(box, view) {
  renderInto(box, createElement(MomentsPanel, { view }))
}

export function clearMomentsPanel(box) {
  clearInto(box)
}
