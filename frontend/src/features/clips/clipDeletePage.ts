/* Решения страницы после нажатия «Удалить»: окно, соседняя плитка и фокус.
   Ожидание, запрос и отмена живут в clipDeletes; зависимости страницы
   передаются портами, чтобы отложенный ответ видел текущий прогон. */

import { deleteRefusalText as deleteRefusalTextOf } from '../../shared/api/clipRefusals'

export function deleteRefusalTextPage(code: string, say: (key: string, fallback: string) => string): string {
  return deleteRefusalTextOf(code, say)
}

export interface DeletePagePorts {
  allowed(): boolean
  busy(serverKey: string): boolean
  leave(serverKey: string): void
  neighbour(serverKey: string): string
  start(serverKey: string): void
  focus(serverKey: string): void
}

export function requestClipDeletePage(serverKey: string, fromTile: boolean, ports: DeletePagePorts): void {
  if (!serverKey || !ports.allowed() || ports.busy(serverKey)) return

  // Открытый в окне клип уступает место следующему.
  ports.leave(serverKey)

  // Соседа запоминаем ключом: при перерисовке его прежний узел уйдёт.
  const neighbourKey = fromTile ? ports.neighbour(serverKey) : ''
  ports.start(serverKey)
  if (neighbourKey) ports.focus(neighbourKey)
}

export function setDeleteOwnerPage(owner: string, ports: {
  setOwner(owner: string): boolean
  job(): string | null
  rerender(): void
}): void {
  if (ports.setOwner(owner) && ports.job()) ports.rerender()
}

export function undoClipDeletePage(pkey: string, ports: {
  undo(pkey: string): string | null | undefined
  focus(serverKey: string): void
}): void {
  // Фокус был на «Отменить», а она исчезла — он возвращается к клипу.
  const serverKey = ports.undo(pkey)
  if (serverKey) ports.focus(serverKey)
}
