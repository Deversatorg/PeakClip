import { useCallback, useEffect, useSyncExternalStore } from 'react';
import { deletePreset, listPresets, savePreset } from '../../titleStyle';
import { useI18n } from '../../useI18n';
import ConnectedColorPanel from './ConnectedColorPanel';
import ConnectedFramePanel from './ConnectedFramePanel';
import ConnectedSubtitlePanel from './ConnectedSubtitlePanel';
import ConnectedTitlePanel from './ConnectedTitlePanel';
import { colorGradeStore } from './colorGradeStore';
import { useEditorSession } from './editorSession';
import * as framingStore from './framingStore';
import { subtitleNoteStore } from './subtitleNoteStore';
import { subtitleSelectionStore } from './subtitleSelectionStore';
import { titleDurationBounds } from './titlePanelBounds';
import { titleStyleMetaStore } from './titleStyleMetaStore';
import { titleStyleStore } from './titleStyleStore';

/* Панели заголовка, цвета и кадра карточки (порция 5.6.5а) и субтитров (5.6.5б). Раньше legacy.js
   монтировал их островами (renderTitlePanel, renderColorPanel,
   renderFramePanel) и перерисовывал по своим поводам; теперь их рисует сама
   карточка, значения берутся из хранилищ, а правки уходят странице через
   actions — она знает пару карточек момента, вшитое и превью. */

/** @typedef {import('./clipCardModel').PanelActions} PanelActions */

function useMeta() {
  const meta = useSyncExternalStore(titleStyleMetaStore.subscribe, titleStyleMetaStore.getSnapshot,
    titleStyleMetaStore.getSnapshot);
  const settled = useSyncExternalStore(titleStyleMetaStore.subscribe, titleStyleMetaStore.getSettled,
    titleStyleMetaStore.getSettled);
  return { meta: /** @type {any} */ (meta), settled };
}

/** Оформление заголовка. Без настроек (метаданные не пришли) — объяснение. */
export function CardTitlePanel({ domKey, clipSeconds, actions = /** @type {PanelActions | null} */ (null) }) {
  const { t } = useI18n();
  const { meta, settled } = useMeta();
  const subscribe = useCallback(listener => titleStyleStore.subscribe(domKey, listener), [domKey]);
  const read = useCallback(() => titleStyleStore.getSnapshot(domKey), [domKey]);
  const state = useSyncExternalStore(subscribe, read, read);
  if (!state.values) {
    return settled
      ? <p className="clip__panel-empty">{t('js_panel_unavailable', 'Настройки не загрузились. Обновите страницу.')}</p>
      : null;
  }
  return <ConnectedTitlePanel store={titleStyleStore} domKey={domKey} bounds={meta?.bounds || {}}
    durationBounds={titleDurationBounds(meta, clipSeconds)}
    onChange={change => actions?.titleChange(domKey, change)}
    onReturn={() => actions?.titleReturn(domKey)}
    onReset={() => actions?.titleReset(domKey)}
    onPresetApply={id => {
      const preset = listPresets().find(item => item.id === id);
      if (preset) actions?.titlePreset(domKey, preset.values);
    }}
    onPresetDelete={id => { deletePreset(id); }}
    onPresetSave={name => { savePreset(name, titleStyleStore.get(domKey)); }} />;
}

/** Цветокор файла: значения у хранилища, пределы — у метаданных стилей. */
export function CardColorPanel({ domKey, actions = /** @type {PanelActions | null} */ (null) }) {
  const { meta } = useMeta();
  return <ConnectedColorPanel store={colorGradeStore} domKey={domKey} bounds={meta?.color_grade?.bounds || {}}
    onChange={(name, value) => actions?.colorChange(domKey, name, value)}
    onReset={() => actions?.colorReset(domKey)} />;
}

/** Кадр 9:16. Снятая карточка не оставляет на панели «Рендер…» или отказ. */
export function CardFramePanel({ domKey, actions = /** @type {PanelActions | null} */ (null) }) {
  useEffect(() => () => {
    if (framingStore.has(domKey)) framingStore.clearUi(domKey);
  }, [domKey]);
  return <ConnectedFramePanel store={framingStore} domKey={domKey}
    onRerender={() => actions?.frameRerender(domKey)} />;
}

/** Субтитры — только у карточки, открытой в окне: подпись о превью (речи нет,
 * исходник не открылся) говорит про то, что видно сейчас. */
export function CardSubtitlePanel({ domKey, actions = /** @type {PanelActions | null} */ (null) }) {
  const editorSession = useEditorSession();
  const open = useSyncExternalStore(editorSession.subscribe, () => editorSession.getSnapshot().selectedKey === domKey);
  const subscribeNote = useCallback(listener => subtitleNoteStore.subscribe(domKey, listener), [domKey]);
  const readNote = useCallback(() => subtitleNoteStore.getSnapshot(domKey), [domKey]);
  const note = useSyncExternalStore(subscribeNote, readNote, readNote);
  if (!open) return null;
  return <ConnectedSubtitlePanel store={subtitleSelectionStore} domKey={domKey} note={note}
    onChange={change => actions?.subtitleChange(domKey, change)} />;
}
