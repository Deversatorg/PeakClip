import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import ConnectedExportControls from './ConnectedExportControls'
import { ExportUiStore } from './exportUiStore'

it('updates link, menu exclusivity and batch busy from store snapshots', () => {
  const store = new ExportUiStore()
  store.ensure('one', '/old.mp4', '9:16')
  store.ensure('two', '/other.mp4', '9:16')
  const onPrimary = vi.fn()
  const { container } = render(<>
    <ConnectedExportControls store={store} domKey="one" filenameForHref={(href: string) => `name:${href}`}
      getOtherUnbakedCount={() => 2} hasUnbaked decorNote="В файл ляжет: музыка"
      onPrimary={onPrimary} onBurn={() => undefined} onBurnAll={() => undefined}
      onSource={() => undefined} />
    <ConnectedExportControls store={store} domKey="two" filenameForHref={(href: string) => `name:${href}`}
      getOtherUnbakedCount={() => 2} hasUnbaked={false} decorNote=""
      onPrimary={() => undefined} onBurn={() => undefined} onBurnAll={() => undefined}
      onSource={() => undefined} />
  </>)
  act(() => store.setLink('one', '/new.mp4'))
  expect(container.querySelector('.clip__download')).toHaveAttribute('href', '/new.mp4')
  expect(container.querySelector('.clip__download')).toHaveAttribute('download', 'name:/new.mp4')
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
