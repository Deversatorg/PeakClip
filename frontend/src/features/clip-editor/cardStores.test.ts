import { expect, it } from 'vitest'
import { clearCardStores } from './cardStores'
import { clipTitleStore } from './clipTitleStore'
import { colorGradeStore } from './colorGradeStore'
import { DecorBaselineStore, NO_DECOR } from './decorModel'
import { exportUiStore } from './exportUiStore'
import * as framingStore from './framingStore'
import { musicPicks } from './musicPickStore'
import { subtitleNoteStore } from './subtitleNoteStore'
import { titleStyleStore } from './titleStyleStore'
import * as versionStore from './versionStore'

it('сброс снимает состояние карточек прошлого прогона во всех хранилищах и помнит пакетный прожиг', () => {
  const baked = new DecorBaselineStore()
  clipTitleStore.set('k1', 'Гол')
  titleStyleStore.set('k1', { size: 1 })
  colorGradeStore.set('k1', { brightness: 0.2, contrast: 1, saturation: 1, gamma: 1 })
  musicPicks.set('k1', { id: 't1' } as never)
  subtitleNoteStore.set('k1', 'Файл без субтитров')
  versionStore.setVersions('k1', [{ version_id: 'v1' }] as never, 'v1')
  framingStore.ensure('k1')
  baked.set('k1', NO_DECOR)

  clearCardStores({ baked, batchBusy: () => true })

  expect(clipTitleStore.getSnapshot('k1')).toBe('')
  expect(titleStyleStore.has('k1')).toBe(false)
  expect(colorGradeStore.getSnapshot('k1')).toBeNull()
  expect(musicPicks.getSnapshot('k1')).toBeNull()
  expect(subtitleNoteStore.getSnapshot('k1')).toBe('')
  expect(versionStore.getSnapshot('k1')).toBeUndefined()
  expect(framingStore.getSnapshot('k1')).toBeUndefined()
  expect(baked.has('k1')).toBe(false)
  expect(exportUiStore.batchBusy).toBe(true)

  clearCardStores({ baked, batchBusy: () => false })
})
