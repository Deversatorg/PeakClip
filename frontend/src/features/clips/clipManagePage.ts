/* Правила набора и видимость кнопок страницы. Состояние прогона и перевод
   читаются при каждом вызове: поздний ответ не может пользоваться старым. */

import {
  clipHidden as clipHiddenOf, extendAllowed as extendAllowedOf,
  manageAllowed as manageAllowedOf, replaceAllowed as replaceAllowedOf,
  type ClipKeys, type KeySet, type RunFacts,
} from './clipRules'

export function runRulesPage(facts: Omit<RunFacts, 'deck'>, deck: () => unknown): RunFacts {
  return { ...facts, deck }
}

export function clipHiddenPage(c: ClipKeys | null | undefined, job: string | null,
  pending: KeySet, gone: KeySet): boolean {
  return clipHiddenOf(c, job, pending, gone)
}

export function manageAllowedPage(run: RunFacts): boolean { return manageAllowedOf(run) }
export function extendAllowedPage(run: RunFacts): boolean { return extendAllowedOf(run) }
export function replaceAllowedPage(run: RunFacts): boolean { return replaceAllowedOf(run) }

interface ElementLike {
  hidden?: boolean
  disabled?: boolean
  textContent?: string | null
  setAttribute?(name: string, value: string): void
}

export function syncManagePage(ports: {
  manageAllowed(): boolean
  replaceAllowed(): boolean
  extendAllowed(): boolean
  sequential(): boolean
  setManage(allowed: boolean, replaceAllowed: boolean): void
  element(id: string): ElementLike | null
  translate(key: string, fallback: string): string
  closeMoments(): void
  syncOpsMarks(): void
}): void {
  const on = ports.manageAllowed()
  ports.setManage(on, ports.replaceAllowed())
  const del = ports.element('clipStageDelete')
  if (del) del.hidden = !on
  const swap = ports.element('clipStageReplace')
  if (swap) swap.hidden = !ports.replaceAllowed()

  const bar = ports.element('clipManageBar')
  if (bar) bar.hidden = !ports.extendAllowed()
  const add = ports.element('clipAddBtn')
  if (add) {
    // В «подряд» добавляются следующие части записи.
    const key = ports.sequential() ? 'js_clip_add_seq' : 'js_clip_add'
    add.setAttribute?.('data-i18n', key)
    add.textContent = ports.translate(key, ports.sequential() ? '+ Следующие части' : '+ Ещё клип')
  }
  const pick = ports.element('clipPickBtn')
  if (pick) pick.hidden = ports.sequential()
  if (!ports.extendAllowed() || ports.sequential()) ports.closeMoments()
  ports.syncOpsMarks()
}

export function settleRunPage(data: unknown, ports: {
  settle(data: unknown): void
  adopt(extension: unknown, announce: boolean): void
  syncManage(): void
  manageAllowed(): boolean
  extensionBusy(): boolean
  watchExtension(): void
}): void {
  ports.settle(data)
  // При первом знакомстве с дорезкой заготовки видны без старых сообщений.
  const extension = data && (data as { extension?: unknown }).extension
  ports.adopt(extension, false)
  ports.syncManage()
  if (ports.manageAllowed() && ports.extensionBusy()) ports.watchExtension()
}
