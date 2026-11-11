import { useSyncExternalStore } from 'react';
import { useI18n } from '../../useI18n';
import { batchBurnStore } from './batchBurnStore';

/* «Вшить во все клипы» в шапке колоды: взвести, подтвердить или отменить.
   Ход и итог пакета пишет exportActions через batchBurnStore. */
export default function BurnAllButton({ store = batchBurnStore }) {
  const { t } = useI18n();
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const label = state.text ?? (state.armed
    ? t('js_burn_all_confirm', 'Точно вшить во все видео?')
    : t('js_burn_all_btn', 'Вшить во все клипы'));
  const classes = ['btn', 'btn--burn-all', state.armed && 'is-armed', state.running && 'is-burning',
    state.success && 'is-success'].filter(Boolean).join(' ');
  return <>
    <button type="button" className={classes} id="burnAllTitlesBtn" disabled={state.running}
      title={t('js_burn_all_title', 'Вшить оформление во все клипы, где оно ещё не вшито. Прежние версии сохранятся')}
      onClick={() => (state.armed ? store.confirm() : store.arm())}>
      {label}
    </button>
    {state.armed ? <button type="button" className="btn--burn-all-cancel" onClick={() => store.disarm()}>
      {t('js_burn_cancel', 'Отмена')}
    </button> : null}
  </>;
}
