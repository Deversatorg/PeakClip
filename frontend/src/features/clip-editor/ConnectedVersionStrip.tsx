import { useCallback, useSyncExternalStore } from 'react'
import VersionStrip from './VersionStrip'
import * as versionStore from './versionStore'

const EMPTY = Object.freeze({ versions: [], activeVersion: null, busy: false, status: null, error: null })

export default function ConnectedVersionStrip({ domKey, onSwitch }: {
  domKey: string
  onSwitch: (versionId: string | number) => void
}) {
  const subscribe = useCallback((listener: () => void) => versionStore.subscribe(domKey, listener), [domKey])
  const snapshot = useCallback(() => versionStore.getSnapshot(domKey) ?? EMPTY, [domKey])
  const state = useSyncExternalStore(subscribe, snapshot, snapshot)
  return <VersionStrip domKey={domKey} versions={state.versions} activeVersion={state.activeVersion}
    busy={state.busy} status={state.error ? '' : state.status}
    error={state.error} onSwitch={onSwitch} />
}
