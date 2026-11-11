import { useCallback, useEffect, useSyncExternalStore } from 'react';
import { useI18n } from '../../useI18n';
import ConnectedFootageCatalog from './ConnectedFootageCatalog';
import { ConnectedFootageSelection } from './ConnectedFootageSelection';
import { footageLayoutKey } from './footageLayout';
import { footageSelectionStore } from './footageSelectionStore';

/* Вкладка «Вставка» карточки (порция 5.6.5г). Раньше legacy.js монтировал в неё
   острова (renderFootageSelection, renderFootageCatalog) и сам писал подпись о
   вшитом в .clip__foot-state; теперь панель рисует сама карточка из
   footageSelectionStore и каталога страницы. Что значит щелчок (подготовить
   ролик, запомнить выбор, собрать кадр поверх плеера) — у страницы, через port.
   Кадр с роликом поверх плеера (FootageComposite) пока ставит legacy.js: он
   часть плеера и переезжает вместе с ним.

   @typedef {import('./clipCardModel').FootagePort} FootagePort */

function useFootage(domKey) {
  const subscribe = useCallback(listener => footageSelectionStore.subscribe(domKey, listener), [domKey]);
  const read = useCallback(() => footageSelectionStore.getSnapshot(domKey), [domKey]);
  return useSyncExternalStore(subscribe, read, read);
}

/** Выбранный ролик и раскладка. Снятая карточка не оставляет «Готовлю ролик…». */
function CardFootageSelection({ domKey, port }) {
  useEffect(() => () => { footageSelectionStore.setStatus(domKey, null); }, [domKey]);
  return <ConnectedFootageSelection store={footageSelectionStore} domKey={domKey}
    onPosition={position => port.position(domKey, position)}
    onValue={(name, value) => port.value(domKey, name, value)}
    onRemove={() => port.clear(domKey)} />;
}

/** Что из выбора уже вшито в файл: та же вставка — или убранная, но ещё в файле. */
function FootageBurnedNote({ domKey }) {
  const { t } = useI18n();
  const { pick, burned } = useFootage(domKey);
  const text = pick && burned === footageLayoutKey(pick)
    ? t('js_foot_burned_same', 'Эта вставка уже вшита в файл.')
    : !pick && burned
      ? t('js_foot_burned_gone', 'Вставка убрана, но в файле она ещё есть. Нажмите «Вшить в MP4», чтобы убрать её из видео.')
      : '';
  return <p className="clip__foot-state" aria-live="polite">{text}</p>;
}

/** Библиотека роликов и загрузка своего. Снятая карточка забывает свой раздел. */
function CardFootageCatalog({ domKey, port }) {
  port.catalog.ensure(domKey);
  useEffect(() => () => port.release(domKey), [port, domKey]);
  return <ConnectedFootageCatalog controller={port.catalog} selectionStore={footageSelectionStore} domKey={domKey}
    onAdded={item => port.added(domKey, item)}
    onPick={id => port.pick(domKey, id)}
    onDelete={id => port.remove(domKey, id)} />;
}

/** Панель «Вставка»: только у клипа с вертикалью, иначе — почему её нет. */
export function CardFootagePanel({ domKey, footage, port = /** @type {FootagePort | null} */ (null) }) {
  return <div className="clip__style clip__footpanel" data-clip-id={domKey} data-vertical={footage.vertical ? '1' : '0'}>
    {footage.vertical ? <>
      <div className="clip__panel-head"><p className="clip__panel-hint">{footage.hint}</p></div>
      <div className="clip__foot-pick-mount">{port ? <CardFootageSelection domKey={domKey} port={port} /> : null}</div>
      {port ? <FootageBurnedNote domKey={domKey} /> : <p className="clip__foot-state" aria-live="polite" />}
      <div className="clip__foot-catalog-mount">{port ? <CardFootageCatalog domKey={domKey} port={port} /> : null}</div>
    </> : <p className="clip__panel-empty">{footage.noVertical}</p>}
  </div>;
}
