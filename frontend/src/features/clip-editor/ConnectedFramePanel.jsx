import { useCallback, useSyncExternalStore } from 'react';
import FramePanel from './FramePanel';
import { clipFileLinksStore } from './clipFileLinksStore';
import { frameSourceUrl } from './frameSource';

/** The editor owns the clip's framing state and file links; the panel observes both. */
export default function ConnectedFramePanel({ store, domKey, links = clipFileLinksStore, onModeChange, onRerender }) {
  const subscribe = useCallback(listener => store.subscribe(domKey, listener), [store, domKey]);
  const snapshot = useCallback(() => store.getSnapshot(domKey), [store, domKey]);
  const state = useSyncExternalStore(subscribe, snapshot, snapshot);
  const subscribeLinks = useCallback(listener => links.subscribe(domKey, listener), [links, domKey]);
  const readWideUrl = useCallback(() => links.getSnapshot(domKey).wideUrl, [links, domKey]);
  const wideUrl = useSyncExternalStore(subscribeLinks, readWideUrl, readWideUrl);
  if (!state) return null;
  return <FramePanel domKey={domKey} mode={state.mode} crop={state.manual_crop}
    locked={state.aspect_locked} cleanWideUrl={frameSourceUrl(wideUrl, state.active_version)} status={state.status}
    busy={state.busy} badge={state.badge}
    onModeChange={mode => { store.setMode(domKey, mode); onModeChange?.(); }}
    onCropChange={crop => store.setCrop(domKey, crop)}
    onLockChange={locked => store.setLocked(domKey, locked)}
    onCenter={() => store.center(domKey)} onRerender={onRerender} />;
}
