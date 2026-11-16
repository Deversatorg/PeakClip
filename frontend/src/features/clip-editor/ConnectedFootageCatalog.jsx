import { useCallback, useSyncExternalStore } from 'react'
import { FootageCategoryChips } from './FootageCatalog'
import { ConnectedFootageGrid } from './ConnectedFootageSelection'
import FootageUpload from './FootageUpload'

export default function ConnectedFootageCatalog({ controller, selectionStore, domKey,
  onPick, onDelete, onAdded, pageSignal = null }) {
  const subscribe = useCallback(listener => controller.subscribe(domKey, listener), [controller, domKey])
  const getSnapshot = useCallback(() => controller.getSnapshot(domKey), [controller, domKey])
  const state = useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
  if (!state) return null

  return <>
    <FootageCategoryChips items={state.items} category={state.category}
      onCategory={category => {
        controller.setCategory(domKey, category)
        if (state.error) controller.load(domKey)
      }} />
    <FootageUpload domKey={domKey} pageSignal={pageSignal} visible={state.category === 'own' && !!state.data}
      linksAllowed={!!state.data?.links} uploadMb={Number(state.data?.upload_mb) || 500}
      ownLimit={Number(state.data?.own_limit) || 30} ownRetentionDays={Number(state.data?.own_retention_days) || 10}
      expanded={state.uploadOpen} status={state.uploadStatus}
      onExpandedChange={open => controller.setUploadOpen(domKey, open)}
      onStatus={(text, kind) => controller.setUploadStatus(domKey, text ? { text, kind } : null)}
      onAdded={onAdded} />
    <ConnectedFootageGrid store={selectionStore} domKey={domKey}
      items={state.items} category={state.category} loading={state.loading} error={state.error}
      onShowOwn={() => controller.showOwn(domKey)} onPick={onPick} onDelete={onDelete} />
  </>
}
