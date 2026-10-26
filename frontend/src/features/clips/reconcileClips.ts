export interface ClipReconcileEntry {
  html?: string
  key?: string | null
  sig?: string
}

export interface ClipReconcileOptions<E extends ClipReconcileEntry = ClipReconcileEntry> {
  make?: (entry: E) => HTMLElement | null
  dispose?: (node: HTMLElement) => void
}

export function makeHtmlEntry(entry: ClipReconcileEntry): HTMLElement | null {
  if (typeof entry.html !== 'string') return null
  const holder = document.createElement('div')
  holder.innerHTML = entry.html.trim()
  const node = holder.firstElementChild
  if (!(node instanceof HTMLElement)) return null
  if (entry.sig !== undefined) node.dataset.clipSig = entry.sig
  return node
}

/**
 * Incremental results reuse keyed DOM nodes so a new clip does not restart
 * an already playing video or erase an in-progress edit. A changed signature
 * replaces only an untouched node; a touched card keeps its local state.
 */
export function reconcileClips<E extends ClipReconcileEntry>(
  list: HTMLElement,
  entries: readonly E[],
  options: ClipReconcileOptions<E> = {},
): HTMLElement[] {
  // Discard non-element children left by earlier innerHTML-based rendering.
  Array.from(list.childNodes).forEach((node) => {
    if (node.nodeType !== 1) node.remove()
  })

  const make = options.make ?? makeHtmlEntry
  const dispose = options.dispose ?? (() => {})

  const alive = new Map<string, HTMLElement>()
  for (const node of Array.from(list.children)) {
    const key = (node as HTMLElement).dataset.clipKey
    if (key && !alive.has(key)) alive.set(key, node as HTMLElement)
  }

  const order: HTMLElement[] = []
  const fresh: HTMLElement[] = []
  for (const entry of entries) {
    let node = entry.key ? alive.get(entry.key) ?? null : null
    if (node) {
      alive.delete(entry.key!)
      if (node.dataset.clipSig !== entry.sig && node.dataset.touched !== '1') {
        const next = make(entry)
        if (next) {
          dispose(node)
          node.replaceWith(next)
          node = next
          fresh.push(next)
        }
      }
    } else {
      node = make(entry)
      if (!node) continue
      if (entry.key) fresh.push(node)
    }
    order.push(node)
  }

  for (const node of Array.from(list.children) as HTMLElement[]) {
    if (!order.includes(node)) {
      dispose(node)
      node.remove()
    }
  }

  // Leave a node in place when it already occupies the desired position.
  let ref: ChildNode | null = list.firstChild
  for (const node of order) {
    if (ref === node) {
      ref = node.nextSibling
      continue
    }
    list.insertBefore(node, ref)
  }
  return fresh
}
