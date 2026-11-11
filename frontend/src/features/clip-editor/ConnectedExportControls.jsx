import { useCallback, useSyncExternalStore } from 'react'
import ExportControls from './ExportControls'
import { exportFilename } from './exportFilename'

const EMPTY = Object.freeze({ href: '', fmt: '', open: false, busy: false, batchBusy: false })
const EMPTY_DETAILS = Object.freeze({ title: '', hasUnbaked: false, decorNote: '' })

export default function ConnectedExportControls({ store, domKey,
  getOtherUnbakedCount, ...props }) {
  const subscribe = useCallback(listener => store.subscribe(domKey, listener), [store, domKey])
  const getSnapshot = useCallback(() => store.getSnapshot(domKey) ?? EMPTY, [store, domKey])
  const state = useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
  const getDetails = useCallback(() => store.getDetails(domKey) ?? EMPTY_DETAILS, [store, domKey])
  const details = useSyncExternalStore(subscribe, getDetails, getDetails)
  return <ExportControls {...props} hasUnbaked={details.hasUnbaked}
    decorNote={details.decorNote} href={state.href} fmt={state.fmt}
    filename={exportFilename(details.title, state.href)} busy={state.busy} batchBusy={state.batchBusy}
    otherUnbakedCount={state.open ? getOtherUnbakedCount() : 0} open={state.open}
    onOpenChange={open => store.setOpen(domKey, open)} />
}
