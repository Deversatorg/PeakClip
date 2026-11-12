import { useEffect, useSyncExternalStore } from 'react'
import VerdictFacts from './VerdictFacts'
import { verdictStore, type VerdictStore } from './verdictStore'

/* Итог прогона над колодой (6.6в). Узел #clipsVerdict остаётся тем же:
   на нём стоят стили и сценарии. Итог уходит вместе с формой — раньше он
   жил в её узле и пропадал с ним. */
export default function ClipsVerdict({ store = verdictStore }: { store?: VerdictStore }) {
  const facts = useSyncExternalStore(store.subscribe, store.getSnapshot)
  useEffect(() => () => store.set([]), [store])
  return <div className="verdict" id="clipsVerdict">{facts.length ? <VerdictFacts facts={facts} /> : null}</div>
}
