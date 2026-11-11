import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import ConnectedExportControls from './ConnectedExportControls'
import { ExportUiStore } from './exportUiStore'

it('updates link, menu exclusivity and batch busy from store snapshots', () => {
  const store = new ExportUiStore()
  store.ensure('one', '/old.mp4', '9:16')
  store.ensure('two', '/other.mp4', '9:16')
  store.setDetails('one', 'Moment', true, 'В файл ляжет: музыка')
  store.setDetails('two', 'Other', false, '')
  const onPrimary = vi.fn()
  const { container } = render(<>
    <ConnectedExportControls store={store} domKey="one"
      getOtherUnbakedCount={() => 2}
      onPrimary={onPrimary} onBurn={() => undefined} onBurnAll={() => undefined}
      onSource={() => undefined} />
    <ConnectedExportControls store={store} domKey="two"
      getOtherUnbakedCount={() => 2}
      onPrimary={() => undefined} onBurn={() => undefined} onBurnAll={() => undefined}
      onSource={() => undefined} />
  </>)
  act(() => store.setLink('one', '/new.mp4'))
  expect(container.querySelector('.clip__download')).toHaveAttribute('href', '/new.mp4')
  expect(container.querySelector('.clip__download')).toHaveAttribute('download', 'Moment.mp4')
  act(() => store.setDetails('one', 'Renamed', false, ''))
  expect(container.querySelector('.clip__download')).toHaveAttribute('download', 'Renamed.mp4')
  expect(container.querySelector('.clip__download')).not.toHaveClass('is-burn')
  fireEvent.click(screen.getAllByRole('button', { name: /Ещё:/ })[0]!)
  expect(store.getSnapshot('one')?.open).toBe(true)
  fireEvent.click(screen.getAllByRole('button', { name: /Ещё:/ })[1]!)
  expect(store.getSnapshot('one')?.open).toBe(false)
  expect(store.getSnapshot('two')?.open).toBe(true)
  act(() => store.setBatchBusy(true))
  expect(store.getSnapshot('two')?.open).toBe(false)
  expect(screen.getAllByRole('button', { name: /Ещё:/ })[0]).toBeDisabled()
  fireEvent.click(screen.getAllByRole('link')[0]!)
  expect(onPrimary).toHaveBeenCalledOnce()
})
