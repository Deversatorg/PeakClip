// @vitest-environment node
import { beforeEach, expect, it } from 'vitest'
import { TitleStyleStore, type TitleValues } from './titleStyleStore'
import { createTitleStyleActions, type TitleStyleActions, type TitleStyleCard } from './titleStyleActions'

interface Card extends TitleStyleCard { name: string; overlay: boolean }

const PROFILES: Record<string, TitleValues> = {
  tiktok_classic: { size: 1, color: 'white', mode: 'intro' },
  bold: { size: 1.4, color: 'yellow', mode: 'always' },
}

let log: unknown[][]
let styles: TitleStyleStore
let cards: Card[]
let twinsOf: Map<Card, Card[]>
let remembered: TitleValues | null
let actions: TitleStyleActions<Card>

/** Карточка страницы: поле названия с ключом оформления и наложение заголовка. */
function makeCard(name: string, profile: string | null = null, overlay = true): Card {
  const input = { dataset: { clipId: name } as DOMStringMap }
  const card: Card = {
    name, overlay,
    dataset: { clipKey: name, ...(profile ? { profile } : {}) } as DOMStringMap,
    querySelector: (sel: string) =>
      sel === '.clip__title-input' ? input : sel === '.clip__title-overlay' && card.overlay ? { dataset: {} } : null,
  }
  return card
}

beforeEach(() => {
  log = []
  styles = new TitleStyleStore()
  remembered = null
  cards = [makeCard('a'), makeCard('a-ml'), makeCard('b', 'bold'), makeCard('c')]
  twinsOf = new Map([[cards[0]!, [cards[1]!]], [cards[1]!, [cards[0]!]]])
  actions = createTitleStyleActions<Card>({
    styles,
    defaults: id => PROFILES[id] ?? null,
    profile: card => card.dataset.profile,
    recall: () => remembered,
    remember: values => { remembered = { ...values }; log.push(['remember']) },
    pick: style => ({ ...(style as TitleValues) }),
    cards: () => cards,
    twins: card => twinsOf.get(card) ?? [],
    showOverlay: key => log.push(['overlay', key]),
    syncCta: card => log.push(['cta', card.name]),
  })
})

const touched = () => cards.filter(card => card.dataset.touched === '1').map(card => card.name)

it('снимок карточки: умолчания стиля, поверх запомненное, поверх своё; без метаданных — ничего', () => {
  remembered = { color: 'red' }
  expect(actions.ensure('a', 'tiktok_classic', '{"size":2}')).toEqual({ size: 2, color: 'red', mode: 'intro' })
  expect(actions.ensure('a', 'bold'), 'уже есть — не пересобирается').toEqual({ size: 2, color: 'red', mode: 'intro' })
  expect(actions.ensure('x', 'неизвестный')).toBeNull()
  expect(styles.has('x')).toBe(false)
})

it('правка ручки: своя карточка, пара получает тот же снимок, прочие — только правку; помечена и показана только пара', () => {
  actions.ensure('a', 'tiktok_classic')
  actions.ensure('a-ml', 'tiktok_classic')
  actions.ensure('b', 'bold')
  actions.change(cards[0]!, { kind: 'knob', name: 'size', value: 1.2 })

  expect(styles.get('a')).toEqual({ size: 1.2, color: 'white', mode: 'intro' })
  expect(styles.get('a-ml')).toEqual({ size: 1.2, color: 'white', mode: 'intro' })
  expect(styles.get('b'), 'другой профиль: перенесена правка, а не профиль').toEqual({ size: 1.2, color: 'white', mode: 'intro' })
  expect(styles.has('c'), 'карточка без снимка не получает его от правки').toBe(false)
  expect(touched()).toEqual(['a', 'a-ml'])
  expect(log).toEqual([
    ['overlay', 'a'], ['overlay', 'a-ml'], ['cta', 'a-ml'], ['cta', 'b'], ['cta', 'a'], ['remember'],
  ])
  expect(remembered).toEqual({ size: 1.2, color: 'white', mode: 'intro' })
})

it('пресет: своя карточка, подтверждение, наложение, остальные, память — в этом порядке', () => {
  actions.ensure('a', 'tiktok_classic')
  actions.ensure('b', 'bold')
  actions.preset(cards[0]!, { color: 'blue' })
  expect(styles.get('b'), 'прочим карточкам переносится весь снимок правленой').toEqual({ size: 1, color: 'blue', mode: 'intro' })
  // a-ml — пара: получает снимок, хотя своего не было; c без снимка пропускается целиком.
  expect(log).toEqual([['cta', 'a'], ['overlay', 'a'], ['overlay', 'a-ml'], ['cta', 'a-ml'], ['cta', 'b'], ['remember']])
})

it('«Вернуть как в профиле» берёт профиль правленой карточки, без профиля — tiktok_classic', () => {
  actions.ensure('a', 'tiktok_classic')
  actions.ensure('b', 'bold')
  actions.change(cards[2]!, { kind: 'knob', name: 'size', value: 3 })
  log = []
  actions.reset(cards[2]!)
  expect(styles.get('b')).toEqual(PROFILES.bold)
  expect(styles.get('a'), 'профиль b переносится на всех').toEqual(PROFILES.bold)
  actions.reset(cards[0]!)
  expect(styles.get('a')).toEqual(PROFILES.tiktok_classic)
  expect(touched()).toEqual(['a', 'a-ml', 'b'])
})

it('без снимка, поля или метаданных правка, пресет и сброс ничего не делают', () => {
  actions.change(cards[0]!, { kind: 'knob', name: 'size', value: 2 })
  actions.preset(cards[0]!, { color: 'blue' })
  actions.reset(cards[0]!)
  const bare = { ...makeCard('z'), querySelector: () => null }
  actions.reset(bare as Card)
  expect(log).toEqual([])
  expect(touched()).toEqual([])
})

it('наложение возвращается, только если у карточки есть снимок и само наложение', () => {
  actions.reveal(cards[0]!)
  actions.ensure('a', 'tiktok_classic')
  actions.ensure('c', 'tiktok_classic')
  cards[3]!.overlay = false
  actions.reveal(cards[3]!)
  actions.reveal(null)
  actions.reveal(cards[0]!)
  expect(log).toEqual([['overlay', 'a']])
})

it('вшитое оформление версии: поверх умолчаний профиля; убранный заголовок — флаг, режим — умолчание', () => {
  actions.ensure('b', 'bold', { size: 2 })
  actions.restore(cards[2]!, { color: 'green' })
  expect(styles.getSnapshot('b')).toEqual({ values: { size: 1.4, color: 'green', mode: 'always' }, off: false })
  actions.restore(cards[2]!, { mode: 'off', size: 1.1 })
  expect(styles.getSnapshot('b')).toEqual({ values: { size: 1.1, color: 'yellow', mode: 'always' }, off: true })
  for (const junk of [null, 'x', [1]]) actions.restore(cards[2]!, junk)
  expect(styles.isOff('b')).toBe(true)
  expect(log, 'восстановление ничего не помечает и не запоминает').toEqual([])
})
