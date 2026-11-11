import { useEffect, useSyncExternalStore } from 'react'
import { clipsCountStore, type ClipsCountStore } from './clipsCountStore'

/* Число готовых клипов в шапке раздела (6.6в). Новый ключ при каждом прыжке —
   новый узел, и анимация .is-bump идёт с начала. Узел уходит вместе с
   формой — число тоже: раньше legacy.js писал в узел формы, и с ним оно и
   пропадало. */
export default function ClipsCount({ store = clipsCountStore }: { store?: ClipsCountStore }) {
  const { text, bump } = useSyncExternalStore(store.subscribe, store.getSnapshot)
  useEffect(() => () => store.set(null), [store])
  return <span key={bump} className={`clipshead__count${bump ? ' is-bump' : ''}`} id="clipsCount">{text}</span>
}
