import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'

/* React в узле, который нарисовала форма или оболочка карточки. Корень —
   на сам узел: форма при смене пересоздаёт узел, и корень тогда новый.
   Отрисовка синхронная — вызывающий код читает разметку следом. */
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

/* Очистка узла с корнем — через сам корень, без ручной правки разметки:
   изнутри эффекта другого корня (сброс результатов в форме по умолчанию)
   React откладывает работу, и вычищенный руками узел ломал бы её commit. */
export function clearInto(node) {
  const root = roots.get(node)
  if (root) flushSync(() => root.render(null))
  else node.textContent = ''
}
