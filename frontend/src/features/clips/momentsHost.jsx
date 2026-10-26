import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'
import MomentsPanel from './MomentsPanel'

/* Корень панели — на её узле #clipMoments. Узел рисует форма (RunTool или
   RunForm) и при смене формы он новый, поэтому корни лежат по узлу. */
const roots = new WeakMap()

/** Нарисовать панель сразу: legacy.js читает её разметку следом. */
export function renderMomentsPanel(box, view) {
  let root = roots.get(box)
  if (!root) {
    box.textContent = ''
    root = createRoot(box)
    roots.set(box, root)
  }
  flushSync(() => root.render(createElement(MomentsPanel, { view })))
}

export function clearMomentsPanel(box) {
  const root = roots.get(box)
  if (root) {
    root.unmount()
    roots.delete(box)
  }
  box.textContent = ''
}
