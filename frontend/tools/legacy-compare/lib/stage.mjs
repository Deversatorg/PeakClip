/* Окно на новой стороне среза (6.3г): с этой порции страница спрашивает
   «что открыто» и «куда уйти после удаления» у настоящего stageController
   (features/clip-editor/stageController). Срез по-прежнему задаёт окно и
   карточки своими заглушками ($('clipStage'), stageCard), а открытие и
   закрытие — те же заглушки openStage и closeStage, что у старой стороны:
   - окно открыто, когда так говорит $('clipStage'); закрыть его просит
     контроллер, и это closeStage среза;
   - открыть карточку — openStage среза: контроллер сообщает о новой
     открытой карточке через tabOpened, первым делом после session.open;
   - остальное, что контроллер трогает на странице (видимость, плеер,
     субтитры, подпись окна), срезам не наблюдаемо — пустые порты. */

const noop = () => undefined

/**
 * @param {Record<string, any>} world песочница новой стороны (с createStageController и editorSession)
 */
export function stageOver(world) {
  return world.createStageController({
    session: world.editorSession,
    dialog: () => {
      const dialog = world.$('clipStage')
      if (!dialog) return null
      return { open: !!dialog.open, close: () => world.closeStage(),
        setAttribute: noop, removeAttribute: noop, querySelector: () => null }
    },
    card: (/** @type {string | null} */ key) => {
      const card = key === null || key === undefined ? null : world.stageCard(key)
      return card ? { hidden: false, dataset: { ...card.dataset, clipKey: key }, querySelector: () => null } : null
    },
    cards: () => [],
    label: () => '',
    deck: { setOpen: noop, flash: noop },
    media: { activate: noop, close: noop },
    subtitles: { apply: noop, close: noop },
    tabOpened: (/** @type {{ dataset: { clipKey: string } }} */ card) => world.openStage(card.dataset.clipKey),
    placeToasts: noop,
    syncOpsMarks: noop,
    closeDownloadMenus: noop,
  })
}
