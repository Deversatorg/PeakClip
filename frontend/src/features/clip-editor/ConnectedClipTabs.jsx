import { useCallback, useSyncExternalStore } from 'react';
import { useI18n } from '../../useI18n';
import ClipTabs from './ClipTabs';
import { colorGradeStore } from './colorGradeStore';
import { useEditorSession } from './editorSession';
import { footageSelectionStore } from './footageSelectionStore';
import * as framingStore from './framingStore';
import { musicPicks } from './musicPickStore';
import { subtitleSelectionStore } from './subtitleSelectionStore';
import { TAB_CLEAR, tabSummaryOf } from './tabSummary';
import { titleStyleStore } from './titleStyleStore';

/* Хранилища карточки, из которых считаются сводки: подписка и чтение по ключу.
   Функции постоянные — подписка меняется только вместе с ключом. */
const SOURCES = {
  title: [titleStyleStore.subscribe, titleStyleStore.getSnapshot],
  subs: [subtitleSelectionStore.subscribe, key => subtitleSelectionStore.get(key)],
  color: [(key, listener) => colorGradeStore.subscribe(key, listener), key => colorGradeStore.getSnapshot(key)],
  music: [musicPicks.subscribe, musicPicks.getSnapshot],
  footage: [footageSelectionStore.subscribe, key => footageSelectionStore.getSnapshot(key).pick],
  frame: [framingStore.subscribe, key => framingStore.getSnapshot(key)?.mode],
};

function useKeyed([subscribe, read], key) {
  const listen = useCallback(listener => subscribe(key, listener), [subscribe, key]);
  return useSyncExternalStore(listen, () => read(key));
}

/* Кнопки вкладок карточки со сводками. Открытая вкладка — одна на окно
   (editorSession), сводки — из хранилищ карточки: правка в панели сама
   обновляет кнопку. Что делать при выборе и крестике — у страницы. */
export default function ConnectedClipTabs({
  domKey, tabs, onSelect = /** @type {((domKey: string, tab: string) => void) | null} */ (null),
  onClear = /** @type {((domKey: string, tab: string, button: HTMLButtonElement) => void) | null} */ (null),
}) {
  const { t } = useI18n();
  const editorSession = useEditorSession();
  const active = useSyncExternalStore(editorSession.subscribe, () => editorSession.getSnapshot().tab);
  const sources = {
    title: useKeyed(SOURCES.title, domKey),
    subs: useKeyed(SOURCES.subs, domKey),
    color: useKeyed(SOURCES.color, domKey),
    music: useKeyed(SOURCES.music, domKey),
    footage: useKeyed(SOURCES.footage, domKey),
    frame: useKeyed(SOURCES.frame, domKey),
  };
  const shown = tabs.map(({ id, labelKey, label }) => ({
    id, labelKey, label, summary: tabSummaryOf(id, sources, t),
    clearLabel: TAB_CLEAR[id] ? t(...TAB_CLEAR[id]) : null,
  }));
  return <ClipTabs domKey={domKey} tabs={shown} active={active}
    onSelect={id => onSelect?.(domKey, id)} onClear={(id, button) => onClear?.(domKey, id, button)} />;
}
