import { act, createElement, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { clearInto, renderInto } from './nodeRoot'

// Этап 5, порция 5.1: на форме по умолчанию сброс результатов приходит из
// эффекта useRunController (resultsPort.reset при смене аккаунта). Внутри
// эффекта другого корня React откладывает снятие; если узел к тому времени
// вычищен руками, отложенный commit падает на removeChild.

afterEach(() => { document.body.innerHTML = '' })

function Facts() {
  return createElement('div', null, createElement('span', { className: 'vfact' }, 'a'),
    createElement('span', { className: 'vfact' }, 'b'))
}

it('clearing a node from another root’s effect leaves React nothing to trip over', async () => {
  const box = document.createElement('div')
  document.body.append(box)
  renderInto(box, createElement(Facts))
  expect(box.querySelectorAll('.vfact')).toHaveLength(2)

  const errors: unknown[] = []
  const onError = (event: ErrorEvent) => { errors.push(event.error); event.preventDefault() }
  window.addEventListener('error', onError)
  const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
  function Resetter() {
    useEffect(() => { clearInto(box) }, [])
    return null
  }
  const host = document.createElement('div')
  document.body.append(host)
  const outer = createRoot(host, { onUncaughtError: error => errors.push(error) })
  await act(async () => { outer.render(createElement(Resetter)) })
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  window.removeEventListener('error', onError)
  consoleError.mockRestore()

  expect(errors).toEqual([])
  expect(box.querySelectorAll('.vfact')).toHaveLength(0)
  // The same node renders again after the reset.
  await act(async () => { renderInto(box, createElement(Facts)) })
  expect(box.querySelectorAll('.vfact')).toHaveLength(2)
  outer.unmount()
})

it('a node React never rendered into is still emptied', () => {
  const box = document.createElement('div')
  box.innerHTML = '<b>legacy</b>'
  clearInto(box)
  expect(box.innerHTML).toBe('')
})
