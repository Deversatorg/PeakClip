import { clipFileLinksStore } from './clipFileLinksStore'
import { clipTitleProfileStore } from './clipTitleProfileStore'
import { clipTitleStore } from './clipTitleStore'
import { colorGradeStore } from './colorGradeStore'
import { colorPreviewStore } from './colorPreviewStore'
import type { DecorBaselineStore } from './decorModel'
import { exportUiStore } from './exportUiStore'
import { footageSelectionStore } from './footageSelectionStore'
import * as framingStore from './framingStore'
import { musicLaneStore } from './musicLaneStore'
import { musicPicks } from './musicPickStore'
import { subtitleNoteStore } from './subtitleNoteStore'
import { subtitleSelectionStore } from './subtitleSelectionStore'
import { titleOverlayViewStore } from './titleOverlayViewStore'
import { titleStyleStore } from './titleStyleStore'
import * as versionStore from './versionStore'

/* Хранилища карточек редактора — по ключу карточки (порция 6.6в; раньше
   legacy.js держал два одинаковых списка: в resetResultsView и в
   discardRunCards). Ключ карточки ведётся от момента прогона, и при новом
   прогоне или смене задания состояние прошлого держалось бы за его ключи и
   копилось бы от раза к разу. Список один: новое хранилище карточки
   добавляется сюда, и оба сброса его видят. */
export function clearCardStores(page: {
  /** Что вшито в файл — у страницы свой экземпляр. */
  baked: Pick<DecorBaselineStore, 'clear'>
  /** Идёт ли пакетный прожиг «Вшить во все»: он переживает смену прогона. */
  batchBusy(): boolean
}): void {
  titleStyleStore.clear(); titleOverlayViewStore.clearAll()
  clipFileLinksStore.clearAll(); clipTitleStore.clearAll(); clipTitleProfileStore.clearAll()
  musicPicks.clear(); musicLaneStore.clear()
  footageSelectionStore.clearAll()
  versionStore.clearAll()
  exportUiStore.clearAll()
  exportUiStore.setBatchBusy(page.batchBusy())
  colorGradeStore.clear(); colorPreviewStore.clearAll()
  framingStore.clear()
  subtitleSelectionStore.clear(); subtitleNoteStore.clear()
  page.baked.clear()
}
