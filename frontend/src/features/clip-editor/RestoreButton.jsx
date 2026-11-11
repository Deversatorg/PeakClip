import { useCallback, useSyncExternalStore } from 'react';
import { useI18n } from '../../useI18n';
import { restoreStore } from './restoreStore';

/* «Вернуть исходное видео» в подвале карточки: видна, взведена, «Возвращаю…»
   — по restoreStore. Второй щелчок по взведённой — onRestore страницы. */
export default function RestoreButton({
  domKey, label, store = restoreStore,
  onRestore = /** @type {((domKey: string, button: HTMLButtonElement) => void) | null} */ (null),
}) {
  const { t } = useI18n();
  const subscribe = useCallback(listener => store.subscribe(domKey, listener), [store, domKey]);
  const state = useSyncExternalStore(subscribe, () => store.getSnapshot(domKey));
  const text = state.busy ? t('js_restoring', 'Возвращаю…')
    : state.armed ? t('js_restore_confirm', 'Вернуть? Вшитый заголовок пропадёт, название станет прежним')
      : label;
  const classes = ['btn btn--sm btn--ghost clip__restore', state.visible ? '' : 'hidden', state.armed ? 'is-armed' : '']
    .filter(Boolean).join(' ');
  return <button type="button" className={classes} data-clip-id={domKey} disabled={state.busy}
    onClick={event => {
      if (!state.armed) store.arm(domKey);
      else onRestore?.(domKey, event.currentTarget);
    }}>{text}</button>;
}
