import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'

/* React в узле, который нарисовал кто-то другой (форма, legacy.js). Корень —
   на сам узел: форма при смене пересоздаёт узел, и корень тогда новый.
   Отрисовка синхронная — legacy.js читает разметку следом. */
const roots = new WeakMap()

export function renderInto(node, element) {
  let root = roots.get(node)
  if (!root) {
    node.textContent = ''
    root = createRoot(node)
    roots.set(node, root)
  }
  flushSync(() => root.render(element))
}

export function clearInto(node) {
  const root = roots.get(node)
  if (root) {
    root.unmount()
    roots.delete(node)
  }
  node.textContent = ''
}
