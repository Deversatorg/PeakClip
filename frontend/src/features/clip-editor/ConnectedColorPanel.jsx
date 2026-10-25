import { useCallback, useSyncExternalStore } from 'react';
import ColorPanel from './ColorPanel';

/** Values belong to the clip store, including edits from its paired card. */
export default function ConnectedColorPanel({ store, domKey, bounds = {}, onChange, onReset }) {
  const subscribe = useCallback(listener => store.subscribe(domKey, listener), [store, domKey]);
  const snapshot = useCallback(() => store.getSnapshot(domKey), [store, domKey]);
  const values = useSyncExternalStore(subscribe, snapshot, snapshot);
  return values && <ColorPanel domKey={domKey} values={values} bounds={bounds}
    onChange={onChange} onReset={onReset} />;
}
