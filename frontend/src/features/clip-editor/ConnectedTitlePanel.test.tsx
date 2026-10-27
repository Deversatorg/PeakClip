import { act, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import ConnectedTitlePanel from './ConnectedTitlePanel'
import { TitleStyleStore } from './titleStyleStore'
import { deletePreset, savePreset } from '../../titleStyle'

it('updates title controls and the off state from the external store', () => {
  const store = new TitleStyleStore()
  store.ensure('clip-a', { colour: '#ffffff', size: 1, outline: 4, shadow: 2,
    plate: false, plate_colour: '#000000', plate_alpha: 0.5, plate_radius: 16,
    duration: 2.5, mode: 'intro', position: 'center' }, null)
  render(<ConnectedTitlePanel store={store} domKey="clip-a" onChange={() => undefined}
    onReturn={() => undefined} onReset={() => undefined} onPresetApply={() => undefined}
    onPresetDelete={() => undefined} onPresetSave={() => undefined} />)

  expect(screen.getByRole('slider', { name: /Кегль/ })).toHaveValue('1')
  act(() => store.change('clip-a', { kind: 'knob', name: 'size', value: 1.4 }))
  expect(screen.getByRole('slider', { name: /Кегль/ })).toHaveValue('1.4')
  act(() => store.setOff('clip-a', true))
  expect(screen.getByText(/Заголовок убран/)).toBeVisible()
  act(() => store.setOff('clip-a', false))
  expect(screen.getByText(/Заголовок убран/)).not.toBeVisible()
})

it('updates preset lists in mounted panels without remounting them', () => {
  const store = new TitleStyleStore()
  const values = { colour: '#00ff00', size: 1, outline: 4, shadow: 2,
    plate: false, plate_colour: '#000000', plate_alpha: 0.5, plate_radius: 16,
    duration: 2.5, mode: 'intro', position: 'center' }
  store.ensure('clip-a', values, null)
  store.ensure('clip-b', values, null)
  for (const key of ['clip-a', 'clip-b']) {
    render(<ConnectedTitlePanel store={store} domKey={key} onChange={() => undefined}
      onReturn={() => undefined} onReset={() => undefined} onPresetApply={() => undefined}
      onPresetDelete={() => undefined} onPresetSave={() => undefined} />)
  }
  let presetId = ''
  act(() => { presetId = savePreset('Общий зелёный', values)
    .find((preset: { id: string, name: string }) => preset.name === 'Общий зелёный')?.id || '' })
  expect(screen.getAllByRole('button', { name: 'Общий зелёный' })).toHaveLength(2)
  act(() => deletePreset(presetId))
  expect(screen.queryAllByRole('button', { name: 'Общий зелёный' })).toHaveLength(0)
})

it('reads presets changed in another tab when storage fires', () => {
  const entries = new Map<string, string>()
  const storage = {
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => { entries.set(key, value) },
    removeItem: (key: string) => { entries.delete(key) },
  }
  vi.stubGlobal('localStorage', storage)
  const store = new TitleStyleStore()
  const values = { colour: '#ff0000', size: 1, outline: 4, shadow: 2,
    plate: false, plate_colour: '#000000', plate_alpha: 0.5, plate_radius: 16,
    duration: 2.5, mode: 'intro', position: 'center' }
  store.ensure('clip-cross-tab', values, null)
  render(<ConnectedTitlePanel store={store} domKey="clip-cross-tab" onChange={() => undefined}
    onReturn={() => undefined} onReset={() => undefined} onPresetApply={() => undefined}
    onPresetDelete={() => undefined} onPresetSave={() => undefined} />)
  const saved = JSON.stringify([{ id: 'other-tab', name: 'Из другой вкладки', values }])
  storage.setItem('peakclip_title_presets', saved)
  act(() => window.dispatchEvent(new StorageEvent('storage', { key: 'unrelated-key' })))
  expect(screen.queryByRole('button', { name: 'Из другой вкладки' })).toBeNull()
  act(() => window.dispatchEvent(new StorageEvent('storage', { key: 'peakclip_title_presets', newValue: saved })))
  expect(screen.getByRole('button', { name: 'Из другой вкладки' })).toBeVisible()
  storage.removeItem('peakclip_title_presets')
  act(() => window.dispatchEvent(new StorageEvent('storage', { key: null })))
  expect(screen.queryByRole('button', { name: 'Из другой вкладки' })).toBeNull()
})
