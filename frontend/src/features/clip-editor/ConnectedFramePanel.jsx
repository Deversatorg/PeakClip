import { useCallback, useSyncExternalStore } from 'react';
import FramePanel from './FramePanel';

/** The editor owns the clip's framing state; the panel observes that state. */
export default function ConnectedFramePanel({ store, domKey, cleanWideUrl, onModeChange, onRerender }) {
  const subscribe = useCallback(listener => store.subscribe(domKey, listener), [store, domKey]);
  const snapshot = useCallback(() => store.getSnapshot(domKey), [store, domKey]);
  const state = useSyncExternalStore(subscribe, snapshot, snapshot);
  if (!state) return null;
  return <FramePanel domKey={domKey} mode={state.mode} crop={state.manual_crop}
    locked={state.aspect_locked} cleanWideUrl={cleanWideUrl} status={state.status}
    busy={state.busy} badge={state.badge}
    onModeChange={mode => { store.setMode(domKey, mode); onModeChange?.(); }}
    onCropChange={crop => store.setCrop(domKey, crop)}
    onLockChange={locked => store.setLocked(domKey, locked)}
    onCenter={() => store.center(domKey)} onRerender={onRerender} />;
}
