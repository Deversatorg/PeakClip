import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import ConnectedColorPanel from './ConnectedColorPanel'
import { ColorGradeStore } from './colorGradeStore'

const neutral = { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }

describe('ConnectedColorPanel', () => {
  it('keeps two card views current when an edit is applied to their shared clip', () => {
    const store = new ColorGradeStore()
    store.set('chat', neutral)
    store.set('ml', neutral)
    const change = (name: string, value: number) => {
      store.change('chat', name, value)
      store.change('ml', name, value)
    }
    const reset = () => {
      store.reset('chat', neutral)
      store.reset('ml', neutral)
    }
    const { container } = render(<>
      <ConnectedColorPanel store={store} domKey="chat" onChange={change} onReset={reset} />
      <ConnectedColorPanel store={store} domKey="ml" onChange={change} onReset={reset} />
    </>)
    const panels = container.querySelectorAll('.clip__color')
    expect(panels).toHaveLength(2)

    fireEvent.change(within(panels[0] as HTMLElement).getByRole('slider', { name: /Яркость/ }),
      { target: { value: '0.2' } })
    for (const panel of panels) {
      expect(within(panel as HTMLElement).getByText('+0.20')).toBeInTheDocument()
    }

    fireEvent.click(within(panels[1] as HTMLElement).getByRole('button', { name: 'Сбросить цветокор' }))
    expect(screen.queryByText('+0.20')).not.toBeInTheDocument()
    expect(store.get('chat')).toEqual(neutral)
    expect(store.get('ml')).toEqual(neutral)
  })
})
