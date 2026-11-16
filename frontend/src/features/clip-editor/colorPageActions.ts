import { colorDefaults } from '../../colorGrade'
import { changeCardColor, copyColorToTwins, resetCardColor } from './colorGradeActions'
import { ensureColorGrade, versionColorGrade } from './colorGradeState'
import type { ColorGrade, ColorGradeStore } from './colorGradeStore'
import type { ColorPreviewStore } from './colorPreviewStore'

/* Связка цвета карточки со страницей. Значения и порядок их записи живут в
   colorGradeState/colorGradeActions; здесь остаются эффекты плеера и пары. */
export interface ColorPagePorts {
  grades: ColorGradeStore
  previewStore: Pick<ColorPreviewStore, 'setCleanBase'>
  metadata(): unknown
  twins(card: HTMLElement): HTMLElement[]
  preview(card: HTMLElement): void
  syncDownload(card: HTMLElement): void
}

export function createColorPageActions(ports: ColorPagePorts) {
  const { grades } = ports

  function state(key: string, initial: unknown = null) {
    return ensureColorGrade(grades, key, ports.metadata(), initial)
  }

  function restoreVersion(card: HTMLElement, data: Record<string, unknown>): void {
    if (!Object.hasOwn(data, 'color_grade')) return
    const key = card.dataset.clipKey as string
    const values = grades.get(key)
    const defaults = colorDefaults(ports.metadata())
    if (!values || !defaults) return
    grades.set(key, versionColorGrade(defaults, data.color_grade))
  }

  function applyPreview(card: HTMLElement | null | undefined): void {
    if (!card) return
    const player = card.querySelector<HTMLElement>('.clip__player')
    if (!player) return
    ports.previewStore.setCleanBase(card.dataset.clipKey as string, !!player.dataset.footBase)
  }

  function effects(syncCard: (card: HTMLElement) => void = () => {}) {
    return {
      keyOf: (card: HTMLElement) => card.dataset.clipKey,
      twins: ports.twins,
      touch: (card: HTMLElement) => { card.dataset.touched = '1' },
      syncCard,
      syncTwin: (twin: HTMLElement) => {
        ports.preview(twin)
        ports.syncDownload(twin)
      },
    }
  }

  function syncTwins(card: HTMLElement, values: Readonly<ColorGrade> | undefined): void {
    copyColorToTwins(grades, card, values, effects())
  }

  function change(card: HTMLElement | null | undefined, name: string, value: unknown): void {
    changeCardColor(grades, card, name, value, effects(own => {
      ports.syncDownload(own)
      ports.preview(own)
    }))
  }

  function reset(card: HTMLElement | null | undefined): void {
    resetCardColor(grades, card, () => colorDefaults(ports.metadata()), effects(own => {
      ports.syncDownload(own)
      ports.preview(own)
    }))
  }

  return { state, restoreVersion, applyPreview, effects, syncTwins, change, reset }
}
