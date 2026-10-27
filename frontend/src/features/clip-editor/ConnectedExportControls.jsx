import { useCallback, useSyncExternalStore } from 'react'
import ExportControls from './ExportControls'
import { exportFilename } from './exportFilename'

const EMPTY = Object.freeze({ href: '', fmt: '', open: false, busy: false, batchBusy: false })

export default function ConnectedExportControls({ store, domKey, title,
  getOtherUnbakedCount, ...props }) {
  const subscribe = useCallback(listener => store.subscribe(domKey, listener), [store, domKey])
  const getSnapshot = useCallback(() => store.getSnapshot(domKey) ?? EMPTY, [store, domKey])
  const state = useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
  return <ExportControls {...props} href={state.href} fmt={state.fmt}
    filename={exportFilename(title, state.href)} busy={state.busy} batchBusy={state.batchBusy}
    otherUnbakedCount={state.open ? getOtherUnbakedCount() : 0} open={state.open}
    onOpenChange={open => store.setOpen(domKey, open)} />
}
