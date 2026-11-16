import type { EditorPageContext } from './editorPageContext'

/** Кнопки React зовут действия собранной страницы; снятие симметрично bind. */
export function bindEditorPageCommands(page: EditorPageContext, ports: {
  stageCard(key: string | null): HTMLElement | null
  remove(serverKey: string, fromTile: boolean): void
  replace(serverKey: string): void
  add(button: { disabled: boolean } | null): void
  toggleMoments(): void
}) {
  const { stage } = page.actions
  const stopStage = page.provider.bindStage({
    open: key => stage.open(key),
    close: () => stage.close(),
    step: delta => stage.step(delta),
    release: () => stage.release(),
  })
  const selected = () => ports.stageCard(page.view.session.getSnapshot().selectedKey)
  const stopManage = page.provider.bindManage({
    remove: ports.remove,
    replace: ports.replace,
    removeOpen: () => {
      const card = selected()
      if (card) ports.remove(card.dataset.serverKey ?? '', false)
    },
    replaceOpen: () => {
      const card = selected()
      if (card) ports.replace(card.dataset.serverKey ?? '')
    },
    add: ports.add,
    toggleMoments: ports.toggleMoments,
  })
  return () => { stopStage(); stopManage() }
}
