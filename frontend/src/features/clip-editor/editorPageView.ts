import { handleRenderSessionExpiry } from '../../renderSessionExpiry.js'
import { refreshAccount } from '../../useAccount.js'
import { momentSeconds } from '../clips/peakChart'
import { peakChartStore } from '../clips/peakChartStore'
import { deckStore } from '../clips/deckStore'
import { verdictFacts } from '../clips/verdict'
import { verdictStore } from '../clips/verdictStore'
import { clipsCountStore } from '../clips/clipsCountStore'
import { clearCardStores } from './cardStores'
import { VERT_KEY, isNativeVertical } from './clipCardModel'
import { restoreStore } from './restoreStore'
import { SUB_STYLE_LABEL_KEYS as SUB_KEY } from './subtitleModel'
import type { EditorCardPage, EditorPageCards, LatePage } from './editorPageCards'
import type { EditorPageActions } from './editorPageActions'
import type { EditorProvider } from './editorProvider'
import type { CardShellHost } from './editorPageContext'
import type { RunFlagsStore } from '../clips/runFlags'
import type { PageText, Tr } from './editorPageText'

/* Вид результатов прогона на странице (порция 6.6г-г1): плашка, итог и число
   клипов, график, сброс экрана и карточек прошлого прогона. Раньше —
   функции legacy.js с теми же именами. Правила набора клипов и панель
   моментов пока живут в legacy.js: их порты идут через page.late.api. */

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Loose = any

// Имена моделей умного отбора для итога прогона (поле model_track клипа).
const MODEL_TRACK_NAMES: Record<string, string> = { active: 'действующая', staged_v3: 'graded v3' }

export interface EditorPageViewDeps {
  provider: EditorProvider
  late: LatePage
  text: PageText
  flags: RunFlagsStore
  cardShells: CardShellHost
  cards: EditorPageCards
  cardPage: EditorCardPage
  actions: EditorPageActions
}

export function createEditorPageView(deps: EditorPageViewDeps) {
  const { provider, late, text, flags, cardShells, cards, cardPage, actions } = deps
  const { t } = text
  const session = provider.session
  const page = () => {
    if (!late.api) throw new Error('Страница редактора ещё собирается: функции legacy.js недоступны')
    return late.api
  }
  const $ = (id: string) => document.getElementById(id)
  const show = (id: string) => { $(id)!.classList.remove('hidden') }
  const hide = (id: string) => { $(id)!.classList.add('hidden') }

  function showBanner(text: string): void {
    const b = $('banner')
    // Плашка есть только на главной. В истории окно правки открывается само по
    // себе, и отказ открыть прогон иначе пропал бы молча.
    if (!b) { window.alert(text); return }
    b.classList.remove('hidden')
    b.textContent = text
  }

  function askToSignIn(): void {
    window.dispatchEvent(new CustomEvent('peakclip:need-account'))
  }

  /* 401 в редакторе: окно входа и перечитанный аккаунт (P 83c7006), чтобы шапка
     и стор прогона узнали, что сессии больше нет. */
  function sessionExpired(): void {
    handleRenderSessionExpiry({ status: 401 }, { askToSignIn, refreshAccount })
  }

  /* Число готовых клипов в шапке раздела — clipsCountStore и ClipsCount (6.6в). */
  function setClipsCount(n: number | null): void { clipsCountStore.set(n as Loose) }

  function clearVerdict(): void {
    if ($('clipsVerdict')) verdictStore.set([])
    setClipsCount(null)
  }

  function renderVerdict(clips: Loose[], tr: Tr, wantVertical: boolean): void {
    // Итог и число — у формы главной (ClipsVerdict, ClipsCount; 6.6в). В
    // истории формы нет, и итог там не подводится.
    if (!$('clipsVerdict')) return
    setClipsCount(clips.length)
    // Клипов не осталось (удалили все): про формат и субтитры сказать нечего,
    // а «9:16 не вышло» над пустой колодой было бы неправдой. Ноль — в числе.
    verdictStore.set(verdictFacts(clips, !!wantVertical, {
      say: (key, fallback) => t(tr, key, fallback),
      isNativeVertical,
      cropKey: mode => VERT_KEY[mode] || '',
      styleKey: style => (SUB_KEY as Record<string, string>)[style] || '',
      trackName: track => MODEL_TRACK_NAMES[track] || track,
    }))
  }

  /* Ключ карточки ведётся от момента и может повториться в другом задании.
     Перед очисткой состояния задания снимаем карточки, включая тронутые:
     reconcileClips сохраняет их локальные правки внутри одного задания. */
  function discardJobCards(): void {
    actions.stage.close()
    session.replaceClips([])
    cardShells.disposeAll($('clipsList'))
    cardPage.clearVoteControllers()
    const clipsList = $('clipsList')
    if (clipsList) clipsList.innerHTML = ''
    deckStore.clear()
  }

  function clearPageCardStores(): void {
    clearCardStores({ baked: cards.bakedDecor, batchBusy: () => actions.exportActions.isBatchBurning })
  }

  /* Пришёл другой прогон: карточки и состояние ручек прошлого держались бы за
     его ключи и копились бы от раза к разу (runResults.clearJob). */
  function discardRunCards(): void {
    discardJobCards()
    clearPageCardStores()
  }

  /* Экран прогона в исходное состояние: новый запуск и возвращение к идущему
     прогону начинают с одного и того же чистого листа. Параметры — то, что
     страница ждёт от результата (вшитые субтитры, формат), помнит
     runResults.reset; здесь — окно, карточки и график (подписан площадкой). */
  function resetResultsView(platform: string): void {
    // График пиков рисует React (порция 5.4б): новый прогон — пустой график.
    peakChartStore.reset(platform || '')
    // Новый прогон — новые клипы: окно предыдущего закрывается до того, как из
    // него вынут карточку, иначе оно осталось бы висеть пустым.
    discardJobCards()
    if ($('clips-section')) hide('clips-section')
    if ($('plot-section')) hide('plot-section')
    // Скрытый график — всё ещё картинка прошлого прогона (и прошлого аккаунта).
    if ($('plotImg')) $('plotImg')!.removeAttribute('src')
    clearVerdict()
    // Ключи карточек держатся за candidate_id прошлого прогона: без очистки
    // хранилища росли бы от запуска к запуску (features/clip-editor/cardStores).
    clearPageCardStores()
    // Набор нового прогона пополняется до самого конца: удалять из него можно
    // только потом. Отложенные удаления прошлого прогона доходят сами — у
    // каждого свой прогон в ключе.
    flags.reset()
    actions.editorOperations.clipExtension.reset()
    actions.clipRatings.reset()
    restoreStore.clear()
    page().closeMoments()
    page().syncManage()
  }

  /* Связь по времени события: единственное, что у момента и карточки клипа
     заведомо общее. Сравниваются секунды, а не строки: границы клипа по пути
     округляются, и требовать совпадения до символа значило бы не найти карточку
     почти никогда. Не нашлось в пределах трёх секунд — клипа этого момента нет
     (ещё режется или не попал в отбор). */
  function momentCard(moment: Loose): HTMLElement | null {
    if (!moment) return null
    const target = Math.round(momentSeconds(moment))
    let card: HTMLElement | null = null
    let best = Infinity
    document.querySelectorAll<HTMLElement>('#clipsList .clip[data-event-sec]').forEach(node => {
      const diff = Math.abs(Number(node.dataset.eventSec) - target)
      if (diff < best) { best = diff; card = node }
    })
    return card && best <= 3 ? card : null
  }

  function renderPlot(url: string | null | undefined): void {
    if (!url) return
    show('plot-section');
    ($('plotImg') as HTMLImageElement).src = encodeURI(url)
  }

  return {
    showBanner, askToSignIn, sessionExpired, setClipsCount, clearVerdict, renderVerdict,
    discardJobCards, clearPageCardStores, discardRunCards, resetResultsView, momentCard, renderPlot,
  }
}

export type EditorPageView = ReturnType<typeof createEditorPageView>
