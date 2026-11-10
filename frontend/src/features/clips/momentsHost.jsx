import { createElement } from 'react'
import MomentsPanel from './MomentsPanel'
import { clearInto, renderInto } from './nodeRoot'

/** Панель «Свободные моменты» в узле #clipMoments формы; actions — нажатия. */
export function renderMomentsPanel(box, view, actions) {
  renderInto(box, createElement(MomentsPanel, { view, actions }))
}

export function clearMomentsPanel(box) {
  clearInto(box)
}
