import { describe, expect, it, vi } from 'vitest'
import { FootageSelectionStore } from './footageSelectionStore'
import { createFootagePickActions } from './footagePickActions'

/* С 6.5б «свой ролик» — footagePickActions; раньше сценарий вырезал
   footageAdded и setFootageAddStatus из legacy.js. */

/** Карточка с библиотекой вставки: она есть, пока карточка в списке. */
function card(): HTMLElement {
  const node = document.createElement('div')
  node.dataset.clipKey = 'same-clip'
  node.innerHTML = '<div class="clip__footpanel" data-vertical="1"><div class="clip__foot-catalog-mount"></div></div>'
  document.body.appendChild(node)
  return node
}

describe('footage upload handoff', () => {
  it('refreshes and selects on the replacement card when the old card disappears during loading', async () => {
    const oldCard = card()
    const newCard = card()
    let current = oldCard
    const loads: HTMLElement[] = []
    const catalog = {
      setCategory: vi.fn(),
      setUploadStatus: vi.fn(),
      load: vi.fn(async () => {
        loads.push(current)
        if (current === oldCard) current = newCard
      }),
    }
    const store = new FootageSelectionStore()
    const prepare = vi.fn()
    const actions = createFootagePickActions({
      store, catalog,
      state: key => store.ensure(key),
      loadCatalog: async () => ({ items: [{ id: 'new-footage', title: 'Своё' }] }),
      openCard: () => current,
      save: () => undefined, syncCta: () => undefined, preview: () => undefined,
      prepare,
    })

    await actions.added('same-clip', { id: 'new-footage' })
    await new Promise(resolve => setTimeout(resolve))
    expect(loads).toEqual([oldCard, newCard])
    expect(prepare).toHaveBeenCalledWith(newCard)
    expect(store.get('same-clip').pick?.id).toBe('new-footage')
    expect(catalog.setCategory).toHaveBeenCalledWith('same-clip', 'own')

    actions.setAddStatus('same-clip', 'Добавлено', 'success')
    expect(catalog.setUploadStatus).toHaveBeenCalledWith('same-clip', { text: 'Добавлено', kind: 'success' })
    document.body.innerHTML = ''
  })
})
