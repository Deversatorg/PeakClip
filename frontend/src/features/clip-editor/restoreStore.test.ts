// @vitest-environment node
import { expect, it } from 'vitest'
import { RestoreStore, restorableOf } from './restoreStore'

// «Вернуть исходное видео»: видимость по ответу сервера и шаги кнопки.
// Разметка — RestoreButton.test.tsx; возврат — versionActions.test.ts.

it('restorable follows the server flag, or v1 and the active version without it', () => {
  expect(restorableOf({ restorable: false, versions: [{ version_id: 'v1' }], active_version: 'v2' })).toBe(false)
  expect(restorableOf({ versions: [{ version_id: 'v1' }, { version_id: 'v2' }], active_version: 'v2' })).toBe(true)
  expect(restorableOf({ versions: [{ id: 'v1' }], version_id: 'v2' })).toBe(true)
  expect(restorableOf({ versions: [{ version_id: 'v1' }], version_id: 'v1' })).toBe(false)
  expect(restorableOf({ versions: [{ version_id: 'v2' }], active_version: 'v2' }), 'no original').toBe(false)
  expect(restorableOf({ restorable: true })).toBe(true)
  expect(restorableOf({ restorable: 1, versions: null })).toBe(false)
})

it('ask, busy, idle; a new version takes the question back; one notice per change', () => {
  const store = new RestoreStore()
  let notices = 0
  store.subscribe('k', () => { notices++ })
  expect(store.getSnapshot('k')).toEqual({ visible: false, armed: false, busy: false })
  store.reset('k', true)
  store.arm('k')
  expect(store.getSnapshot('k')).toEqual({ visible: true, armed: true, busy: false })
  store.setBusy('k', true)
  store.arm('k')
  expect(store.getSnapshot('k')).toEqual({ visible: true, armed: true, busy: true })
  store.setVisible('k', false)
  expect(store.getSnapshot('k')).toEqual({ visible: false, armed: false, busy: true })
  store.idle('k')
  expect(store.getSnapshot('k')).toEqual({ visible: false, armed: false, busy: false })
  const before = notices
  store.idle('k')
  store.setVisible('k', false)
  expect(notices, 'nothing changed — nothing told').toBe(before)
  store.setBusy('k', true)
  store.arm('k')
  expect(store.getSnapshot('k').armed, 'a busy button cannot be asked again').toBe(false)
  store.idle('k')
  const cleared = notices
  store.clear()
  expect(store.getSnapshot('k').visible).toBe(false)
  expect(notices).toBe(cleared + 1)
})
