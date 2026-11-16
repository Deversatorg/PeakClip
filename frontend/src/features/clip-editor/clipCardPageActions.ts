/* Проводка карточки к состоянию страницы. Разметку рисует ClipCardShell;
   эти действия получают текущий прогон и живую карточку через порты. */
import { clipServerKey } from '../clips/clipRules'
import { fileIdOf } from '../clips/deckModel'
import { mediaUrl } from '../../shared/api/clipUrls'
import { parseColorGrade } from '../../colorGrade.js'
import { pickStyle } from '../../titleStyle.js'
import { clipCardModel as clipCardModelOf, isNativeVertical } from './clipCardModel'
import { ClipVoteController } from './ClipVoteController'
import { colorPreviewStore } from './colorPreviewStore'
import { clipTitleStore } from './clipTitleStore'
import { clipTitleProfileStore } from './clipTitleProfileStore'
import { clipFileLinksStore } from './clipFileLinksStore'
import { titleStyleStore } from './titleStyleStore'
import { exportUiStore } from './exportUiStore'

// Клип сервера и карточка могут содержать старые, неполные поля. Сохраняем
// прежние границы чтения DOM, которые поддерживает модель карточки.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Loose = any

export function createClipCardPageActions(ports: Loose) {
  const voteControllers = new Map<string, ClipVoteController>()
  const initializedMedia = new WeakSet<object>()

  function twinCards(card: Loose): Loose[] {
    const id = card && card.dataset.candidate
    if (!id) return []
    const sel = `#clipsList .clip[data-candidate="${(window.CSS && CSS.escape) ? CSS.escape(id) : id}"]`
    return Array.from(document.querySelectorAll(sel)).filter(other => other !== card)
  }

  function prepareClipEditorState(c: Loose, domKey: string, tr: Loose): void {
    const styleId = c.title_profile || c.subtitle_style || 'tiktok_classic'
    ports.titleStyleActions.ensure(domKey, styleId, c.title_style)
    ports.colorGradeState(domKey, parseColorGrade(c.color_grade))
    const runId = c.run_id || ports.runId() || ''
    if (ports.musicEnabled()) ports.restoreMusicPick(domKey, runId, c.candidate_id)
    ports.restoreFootageState(domKey, runId, c.candidate_id)
    ports.framingState(domKey, c)
    if (c.words) ports.subtitleStates.ensure(domKey, c, runId)
    ports.versionStrip(domKey, c, tr)
  }

  function withCard(key: string, act: (card: Loose) => void): void {
    const card = ports.stageCard(key)
    if (card) act(card)
  }

  function clipCardModel(c: Loose, i: number, tr: Loose, domKey: string,
    opts: Loose = {}, wantVertical = false) {
    const model = clipCardModelOf(c, i, domKey, {
      say: ports.sayIn(tr),
      runId: ports.runId() || '',
      music: ports.musicEnabled(),
      ratings: ports.ratings,
      onTabSelect: ports.selectClipTab,
      onTabClear: (_key: string, id: string, button: Loose) => ports.clipTabClear()(button.closest('.clip'), id, button),
      onRestore: (_key: string, button: Loose) => ports.versionActions.restore(button.closest('.clip'), ports.currentTr()),
      panelActions: ports.panelActions(),
      musicPort: ports.musicPort(),
      footagePort: ports.footagePort(),
    }, { ...opts, wantVertical })
    return {
      ...model,
      media: {
        isVertical: !!mediaUrl(c.vertical_url) || isNativeVertical(c),
        fileId: fileIdOf(c),
        bakedGrade: (() => { const grade = parseColorGrade(c.color_grade); return grade ? JSON.stringify(grade) : '' })(),
        preload: (opts.hero !== undefined ? opts.hero : i === 0) ? 'metadata' : 'none',
        src: (mediaUrl(c.vertical_url) || mediaUrl(c.url)) + '#t=0.1',
        onVersionSwitch: (id: string) => withCard(domKey, card => ports.switchCardVersion(card, id, ports.currentTr())),
        onFootageVideoError: (video: Loose) => withCard(domKey, card => ports.handleFootageVideoError(card, video)),
      },
      header: { ...model.header, onTitleInput: (e: Loose) => ports.titleTextActions.input(e.target),
        onTitleKeyDown: (e: Loose) => ports.titleTextActions.keydown(e) },
      extras: { ...model.extras, onCopy: async (text: string) => {
        try { await navigator.clipboard.writeText(text); return true }
        catch { return false }
      } },
      voteView: model.vote ? clipVoteView(c) : null,
      exportControls: {
        store: exportUiStore, domKey,
        getOtherUnbakedCount: () => ports.unbakedCards().length,
        onPrimary: () => withCard(domKey, card => ports.exportActions.burnAndDownload(card, ports.currentTr())),
        onBurn: () => withCard(domKey, card => ports.burnSingleCard(card, ports.currentTr())),
        onBurnAll: () => withCard(domKey, card => ports.exportActions.burnAllCards(ports.currentTr(), card)),
        onSource: () => withCard(domKey, card => ports.exportActions.downloadSource(card, ports.currentTr())),
      },
    }
  }

  function returnTitle(card: Loose): void {
    [card, ...twinCards(card)].forEach(one => {
      const field = one.querySelector('.clip__title-input')
      if (!field) return
      titleStyleStore.setOff(field.dataset.clipId, false)
      one.dataset.touched = '1'
      ports.syncDownloadCta(one)
    })
    ports.titleStyleActions.reveal(card)
  }

  function titleStyleForBurn(domKey: string) {
    const style = pickStyle(titleStyleStore.get(domKey))
    if (!style || !titleStyleStore.isOff(domKey)) return style
    return { ...style, mode: 'off' }
  }

  function renderClipMedia(card: Loose, entry: Loose): void {
    const key = card?.dataset.clipKey
    if (!key || !entry || initializedMedia.has(card)) return
    initializedMedia.add(card)
    const c = entry.clip
    const grade = parseColorGrade(c.color_grade)
    colorPreviewStore.set(key, { bakedGrade: grade ? JSON.stringify(grade) : '', cleanBase: false })
  }

  function clearVoteControllers(): void {
    for (const controller of voteControllers.values()) controller.dispose()
    voteControllers.clear()
  }

  function clipVoteView(c: Loose) {
    const clipKey = clipServerKey(c)
    const jobId = ports.runSnapshot.jobId || ''
    const id = JSON.stringify([jobId, clipKey])
    let controller = voteControllers.get(id)
    if (!controller) {
      controller = new ClipVoteController(c.rating || null, undefined, rating => {
        ports.runSnapshot.clips.forEach((clip: Loose) => { if (clipServerKey(clip) === clipKey) clip.rating = rating })
      })
      voteControllers.set(id, controller)
    }
    return {
      runId: jobId, clipKey, rating: c.rating || null,
      t: (...args: Loose[]) => ports.t(ports.currentTr(), ...args), controller, variant: 'card',
    }
  }

  function syncClipHeaderState(card: Loose, entry: Loose, fresh = false, changedFile = false): void {
    const key = card?.dataset.clipKey
    if (!key || !entry) return
    const { clip } = entry
    const input = card.querySelector('.clip__title-input')
    const wide = mediaUrl(clip.url)
    const vertical = mediaUrl(clip.vertical_url)
    const serverLinks = {
      wideUrl: wide, originalUrl: wide, verticalUrl: vertical,
      subtitleUrl: mediaUrl(clip.subtitle_url),
    }
    const serverTitle = clip.title || clip.clip || ''
    const serverProfile = clip.title_profile ?? clip.subtitle_style ?? ''
    if (fresh) clipTitleStore.set(key, serverTitle)
    else clipTitleStore.ensure(key, input ? input.value : serverTitle)
    if (fresh) clipTitleProfileStore.set(key, serverProfile)
    else clipTitleProfileStore.ensure(key, serverProfile)
    if (fresh || changedFile) clipFileLinksStore.patch(key, serverLinks)
    else clipFileLinksStore.ensure(key, {
      wideUrl: input?.dataset.url ?? wide,
      originalUrl: input?.dataset.origUrl ?? wide,
      verticalUrl: input?.dataset.vurl ?? vertical,
      subtitleUrl: input?.dataset.sub ?? serverLinks.subtitleUrl,
    })
  }

  return { twinCards, prepareClipEditorState, withCard, clipCardModel,
    returnTitle, titleStyleForBurn, renderClipMedia, clearVoteControllers,
    clipVoteView, syncClipHeaderState }
}
