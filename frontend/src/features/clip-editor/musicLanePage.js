/* Входы музыкальной ленты из карточки. Арифметика выбора фрагмента остаётся
   чистой в shared/media/musicLane; здесь читаются DOM и снимок дорожки. */
import { musicLaneStore } from './musicLaneStore'
import {
  clipDuration as clipDurationOf, clipPeak as clipPeakOf,
  musicFragment as musicFragmentOf, seatFragment as seatFragmentOf,
  trackDuration as trackDurationOf,
} from '../../shared/media/musicLane'

export function musicLane(card) { return card.querySelector('.clip__music-lane') }

export function laneReady(card) {
  return !!musicLane(card) && musicLaneStore.getSnapshot(card.dataset.clipKey).state === 'ready'
}

export function trackDuration(card, pick) {
  const key = card?.dataset?.clipKey
  const lane = key ? null : musicLane(card)
  return trackDurationOf(key ? musicLaneStore.getSnapshot(key).shape : lane && lane.shape, pick)
}

export function clipDuration(card) {
  const box = card.querySelector('.clip__music')
  return clipDurationOf(box && box.dataset.duration)
}

export function clipPeak(card) {
  return clipPeakOf(card.querySelector('.clip__music').dataset.peak)
}

export function musicFragment(card, pick) {
  return musicFragmentOf(pick, { trackLen: trackDuration(card, pick), clipLen: clipDuration(card) })
}

/* Ядро читает форму первой, а пик — только если форма есть. Геттеры сохраняют
   этот порядок, в том числе для карточки с неполными данными. */
export function dropTarget(card, pick) {
  return {
    get shape() { return card?.dataset?.clipKey
      ? musicLaneStore.getSnapshot(card.dataset.clipKey).shape : musicLane(card).shape },
    trackLen: trackDuration(card, pick),
    clipLen: clipDuration(card),
    get peak() { return clipPeak(card) },
  }
}

export function seatFragment(card, pick) {
  seatFragmentOf(pick, dropTarget(card, pick))
}
