import { normalizeSubState, type SubtitleState } from './subtitleModel'
import type { SubtitleSelectionStore } from './subtitleSelectionStore'
import type { SubtitleNoteStore } from './subtitleNoteStore'

type SubtitleChange = Parameters<SubtitleSelectionStore['change']>[1]

/* Субтитры карточки со стороны страницы (порция 6.4д; раньше — legacy.js:
   setSubtitleNote, storeSubtitleState, changeSubtitleSelection,
   subtitlesForBurn). Выбор живёт в subtitleSelectionStore; здесь — какая
   карточка пишет, пара одного момента и что уходит в прожиг.

   Ключ выбора — data-clip-id поля названия карточки. Прогон и момент
   карточки нужны хранилищу, чтобы помнить выбор между прогонами. */

export interface SubtitleCardPorts {
  states: Pick<SubtitleSelectionStore, 'save' | 'change' | 'get'>
  notes: Pick<SubtitleNoteStore, 'set'>
  /** Карточка, открытая в окне под этим ключом. */
  openCard(key: string): HTMLElement | null
  twins(card: HTMLElement): HTMLElement[]
  syncCta(card: HTMLElement): void
  /** Превью субтитров карточки (сравнивает окно и файл). */
  preview(card: HTMLElement): void
}

export function createSubtitleCardActions(ports: SubtitleCardPorts) {
  const field = (card: HTMLElement | null | undefined) =>
    card ? card.querySelector<HTMLElement>('.clip__title-input') : null

  /** Подпись под субтитрами — только у карточки, которую показывает окно. */
  function note(card: HTMLElement, text: string): void {
    const key = card.dataset.clipKey as string
    if (ports.openCard(key) !== card) return
    ports.notes.set(key, text)
  }

  function store(card: HTMLElement | null | undefined, state: SubtitleState): void {
    const input = field(card)
    if (!card || !input) return
    ports.states.save(input.dataset.clipId as string, state, card.dataset.runId, card.dataset.candidate)
  }

  /* Субтитры уходят в файл, а файл у пары один: вторая карточка получает тот
     же выбор, обе помечены «правлено» и пересчитывают «Скачать». */
  function change(card: HTMLElement | null | undefined, edit: SubtitleChange): void {
    const input = field(card)
    if (!card || !input) return
    const next = ports.states.change(input.dataset.clipId as string, edit,
      card.dataset.runId, card.dataset.candidate)
    ;[card, ...ports.twins(card)].forEach(one => {
      if (one !== card) store(one, next)
      one.dataset.touched = '1'
      ports.syncCta(one)
    })
    ports.preview(card)
  }

  /* Блок subtitles запроса прожига. У клипов без слов — ничего: их субтитры
     вшиты при нарезке, и сервер идёт прежним путём. */
  function forBurn(card: HTMLElement | null | undefined): { enabled: boolean, style: string, position: string } | undefined {
    const input = field(card)
    if (!card || !input || !card.dataset.words) return undefined
    const st = ports.states.get(input.dataset.clipId as string) || normalizeSubState({})
    return { enabled: st.enabled, style: st.style, position: st.position }
  }

  return { note, store, change, forBurn }
}

export type SubtitleCardActions = ReturnType<typeof createSubtitleCardActions>
