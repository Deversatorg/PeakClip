import { useEffect, useLayoutEffect, useRef, useSyncExternalStore } from 'react'
import ClipTile from './ClipTile'
import DeckGroup from './DeckGroup'
import PendingTile from './PendingTile'
import { deckStore, tileLabel, type DeckStore, type TileMark } from './deckStore'

/* Колода клипов (этап 5, порция 5.5б; раньше её собирал legacy.js —
   reconcileClips и clipTileHost). Разметка и атрибуты прежние: на них стоят
   стили, делегированные обработчики legacy.js (открытие клипа, удаление,
   замена) и сценарий test_clip_deck_browser.cjs, записанный на старом коде. */

export default function ClipDeck({ store = deckStore }: { store?: DeckStore }) {
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot)
  const root = useRef<HTMLDivElement>(null)
  const classes = ['clipdeck']
  if (state.orientation) classes.push(`clipdeck--${state.orientation}`)
  if (state.manage) classes.push('clipdeck--manage')
  if (state.replace) classes.push('clipdeck--replace')

  // Новые плитки — legacy.js ставит на их кадры ленивую подгрузку.
  useEffect(() => { store.rendered() }, [state.items, store])

  // Фокус после удаления или «Отменить» — на кнопку открытия плитки.
  useLayoutEffect(() => {
    const target = state.focus
    if (!target || !root.current) return
    const tile = [...root.current.querySelectorAll<HTMLElement>('.cliptile[data-server-key]')]
      .find(node => node.dataset.serverKey === target.server)
    tile?.querySelector<HTMLElement>('.cliptile__open')?.focus()
  }, [state.focus])

  return <div className={classes.join(' ')} id="clipDeck" ref={root}>
    {state.items.map((item, index) => {
      if (item.kind === 'group') {
        return <div className="clips__group" key={`group-${index}`}><DeckGroup {...item.group} /></div>
      }
      if (item.kind === 'empty') return <p className="clipdeck__empty" key="empty">{item.text}</p>
      if (item.kind === 'pending') {
        const { pending } = item
        return <div key={item.key} className={`cliptile cliptile--pending${pending.working ? ' is-working' : ''}`}
          data-clip-key={pending.domKey} aria-busy="true" data-clip-sig={item.sig}>
          <PendingTile vertical={pending.vertical} label={pending.label} />
        </div>
      }
      const { model } = item
      const edited = state.titles.get(item.key)
      const title = edited ?? model.title
      const replacing = !!model.serverKey && state.replacing.keys.has(model.serverKey)
      const marks: TileMark[] = [...model.marks]
      const burned = state.burned.get(item.key)
      if (burned) marks.push({ kind: 'burned', text: burned })
      if (replacing) marks.push({ kind: 'busy', text: state.replacing.text })
      const label = (template: string, fallback: string) =>
        edited === undefined ? fallback : tileLabel(template, model.labels.rank, title)
      const tileClasses = ['cliptile']
      if (model.hero) tileClasses.push('cliptile--top')
      if (state.open === item.key) tileClasses.push('is-open')
      if (replacing) tileClasses.push('cliptile--replacing')
      if (state.flash === item.key) tileClasses.push('is-flashed')
      return <div key={item.key} className={tileClasses.join(' ')} data-clip-key={model.domKey}
        data-server-key={model.serverKey} data-rank={String(model.rank)} data-src-name={model.sourceName}
        data-clip-sig={item.sig}>
        <ClipTile {...model} title={title} marks={marks} actionsDisabled={replacing}
          openLabel={label(model.labels.open, model.openLabel)}
          replaceLabel={label(model.labels.replace, model.replaceLabel)}
          deleteLabel={label(model.labels.delete, model.deleteLabel)} />
      </div>
    })}
  </div>
}
