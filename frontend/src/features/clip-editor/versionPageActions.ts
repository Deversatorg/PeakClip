import { restorableOf, type RestoreStore } from './restoreStore'
import { createVersionActions, type VersionActionDeps } from './versionActions'
import type { ClipVersion } from './VersionStrip'
import type * as versionStore from './versionStore'

type Card = HTMLElement
type Data = Record<string, unknown>
type Translations = Record<string, string>

/* Серверная история версий и активный файл — снимок одной карточки. */
export function seedVersions(
  store: Pick<typeof versionStore, 'ensure'>, key: string,
  clip: { versions?: readonly ClipVersion[], active_version?: string | number | null } | null,
): void {
  if (clip && Array.isArray(clip.versions)) {
    store.ensure(key, clip.versions, clip.active_version || null)
  }
}

export function setCardVersions(
  store: Pick<typeof versionStore, 'setVersions'>,
  card: Card | null | undefined, versions: unknown, active: string | number | null,
): void {
  if (!Array.isArray(versions)) return
  const key = card?.dataset.clipKey
  if (!key) return
  const current = active || (versions.find(version => version.active) || {}).version_id || null
  store.setVersions(key, versions, current)
}

export function syncCardRestore(
  store: Pick<RestoreStore, 'setVisible'>, card: Card | null | undefined, data: Data,
): void {
  const key = card?.dataset.clipKey
  if (key) store.setVisible(key, restorableOf(data))
}

type PageDeps = Omit<VersionActionDeps, 'applySwitched'> & {
  restoreStyle(card: Card, style: unknown): void
  restoreColor(card: Card, data: Data): void
  applyFrame(card: Card, data: Data, title: string, tr: Translations): void
}

/* Переключённый файл сначала меняет оформление и цвет, затем кадр и ссылки.
   Сетевой запрос и сверка потерянного ответа остаются в versionActions. */
export function createVersionPageActions(deps: PageDeps) {
  const { restoreStyle, restoreColor, applyFrame, ...actions } = deps
  return createVersionActions({
    ...actions,
    applySwitched(target, data, title, tr) {
      restoreStyle(target, data.title_style)
      restoreColor(target, data)
      applyFrame(target, data, title, tr)
    },
  })
}

export function switchVersionOnCard(
  actions: Pick<ReturnType<typeof createVersionActions>, 'switchTo'>,
  card: Card, versionId: string, tr: Translations,
) {
  return actions.switchTo(card, versionId, tr)
}
