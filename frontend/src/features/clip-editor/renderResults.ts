import { colorDefaults, parseColorGrade } from '../../colorGrade.js'
import { mediaUrl } from '../../shared/api/clipUrls'
import { clipHiddenPage } from '../clips/clipManagePage'
import { clipSignature, deckEntries, deckOrientation } from '../clips/deckModel'
import { clipTileModel } from '../clips/clipTileModel'
import { deckStore } from '../clips/deckStore'
import { reconcileClips } from '../clips/reconcileClips'
import { peakChartStore } from '../clips/peakChartStore'
import { clipStore as CLIP_STORE, storeClipData as storeClipDataOf } from '../clips/clipStore'
import { clipsCountStore } from '../clips/clipsCountStore'
import { verdictStore } from '../clips/verdictStore'
import { isNativeVertical } from './clipCardModel'
import { storeClipDataPage } from './clipLinksPage'
import { clipFileLinksStore } from './clipFileLinksStore'
import { clipTitleStore } from './clipTitleStore'
import { clipTitleProfileStore } from './clipTitleProfileStore'
import { colorGradeStore } from './colorGradeStore'
import { colorPreviewStore } from './colorPreviewStore'
import { exportUiStore } from './exportUiStore'
import { musicLaneStore } from './musicLaneStore'
import { restoreStore } from './restoreStore'
import { titleOverlayViewStore } from './titleOverlayViewStore'
import { titleStyleStore } from './titleStyleStore'
import { titleStyleMetaStore } from './titleStyleMetaStore'
import * as versionStore from './versionStore'
import type { EditorPageContext } from './editorPageContext'
import type { RunClip } from '../run/editorRunSnapshot'

type Tr = Record<string, string>
// The server sends more fields than the run snapshot needs to identify a clip.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Clip = RunClip & Record<string, any>
// This is a direct lift of the old layout. Group headings, pending tiles and
// cards have different shapes until they enter the typed deck store.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Loose = any

interface ResultPagePorts {
  renderVerdict(clips: Clip[], tr: Tr, wantVertical: boolean): void
  pendingTiles(tr: Tr, clips: Clip[]): Loose[]
  syncManage(): void
}

/** Layout one server reply into the deck, card stack and card stores.
 * The provider owns the run snapshot; this function preserves the old
 * renderClips order while the last page adapters move out of legacy.js. */
export function createRenderResults(page: EditorPageContext, ports: ResultPagePorts) {
  const runSnapshot = page.run.snapshot
  const runResults = page.actions.runResults
  const clipDeletes = page.actions.editorOperations.clipDeletes
  const titleBurn = page.actions.editorOperations.titleBurn
  const stageMedia = page.actions.stageMedia
  const editorSession = page.view.session
  const clipCardShellHost = page.view.cardShells
  const titleStyles = titleStyleStore
  const titleStyleActions = page.cards.titleStyle
  const colorGrades = colorGradeStore
  const bakedDecor = page.cards.bakedDecor
  const renderVerdict = ports.renderVerdict
  const pendingTiles = ports.pendingTiles
  const syncManage = ports.syncManage
  const currentPage = () => {
    if (!page.late.actions) throw new Error('Страница редактора ещё собирается: раскладка результатов недоступна')
    return page.late.actions
  }
  const currentTr = () => currentPage().currentTr()
  const t = (tr: Tr, key: string, fallback: string) => currentPage().t(tr, key, fallback)
  const stageCard = (key: string | null | undefined) => currentPage().stageCard(key)
  const applySubtitlePreview = (card: HTMLElement) => currentPage().applySubtitlePreview(card)
  const stageKey = () => editorSession.getSnapshot().selectedKey
  const $ = (id: string) => document.getElementById(id)
  const show = (id: string) => $(id)!.classList.remove('hidden')
  const clipHidden = (clip: RunClip) =>
    clipHiddenPage(clip, runSnapshot.jobId, clipDeletes.pending, clipDeletes.gone)
  const storeClipData = (clip: Clip, index: number, runId = '') =>
    storeClipDataPage(clip, index, runId, CLIP_STORE, runResults.runId || '', mediaUrl, storeClipDataOf)
  const colorGradeState = page.cards.color.state
  const prepareClipEditorState = page.cards.cardPage.prepareClipEditorState
  const clipCardModel = page.cards.cardPage.clipCardModel
  const syncClipHeaderState = page.cards.cardPage.syncClipHeaderState
  const renderClipMedia = page.cards.cardPage.renderClipMedia
  const syncExportDetails = page.cards.decor.syncDetails
  const applyFootagePreview = page.cards.footageMedia.applyPreview
  const syncStage = page.actions.stage.sync
  const setDownloadBusy = page.cards.decor.setBusy
  const fillMusicList = page.cards.music.fillMusicList
  const markBaked = page.cards.decor.markBaked
  const applyColorPreview = page.cards.color.applyPreview
  const syncFootagePick = page.cards.footagePicks.sync
  const setClipsCount = (count: number) => clipsCountStore.set(count)

function renderClips(clips: RunClip[], partial: boolean, follow: string | null = null) {
  // Список с сервера запоминается целиком: «Отменить» возвращает клип из
  // него, а не просит сервер заново. Рисуются только клипы, которые сейчас не
  // удаляются и не удалены.
  runSnapshot.setClips(clips, partial);
  const visible = runSnapshot.clips.filter(c => !clipHidden(c)) as Clip[];
  clips = visible;

  // Раздела «Готовые клипы» с деком и итогом нет в истории: там окно правки
  // открывается само по себе (ClipStage без дека), и карточки нужны только
  // в стопке окна. Всё, что про дек и итог, делается, только если они есть.
  if ($('clips-section')) show('clips-section');
  const tr = currentTr();
  const wantVertical = runResults.wantVertical;

  // Сохраняем исходные данные клипов для восстановления повреждённых карточек
  const curRun = runResults.runId || '';
  (clips || []).forEach((c, i) => storeClipData(c, i, curRun));

  // Пока нарезка идёт, итог не показывается: он подводит черту («столько-то
  // клипов, столько-то с субтитрами»), а черта по половине работы — враньё.
  // Сами карточки при этом видны сразу, ради чего всё и делалось.
  // Число готовых — другое дело: оно не итог, а счёт, и растёт на глазах.
  if (partial) {
    if ($('clipsVerdict')) verdictStore.set([]);
    setClipsCount(clips.length);
  } else renderVerdict(clips, tr, wantVertical);

  // Заголовки групп состояния не несут и собираются заново каждый раз — у них
  // нет ключа. Карточки ключ имеют, и именно он их и бережёт.
  //
  // Список собирается один, а раскладывается в два места: в дек плитками и на
  // сцену карточками. Ключ у плитки и у её карточки общий — на нём держится и
  // открытие окна, и обновление названия в плитке после правки.
  // Записи колоды — deckModel (порция 5.5а): заголовки групп, ключи, места и
  // бейджи пары двух топов.
  const entries: Loose[] = deckEntries(clips, (key, fallback) => t(tr, key, fallback));
  // Оформление заголовка уходит в один и тот же файл, значит у пары двух топов
  // оно общее: обе карточки получают одинаковые снимки, и правка ручки в любой
  // из них обновляет обе. Связываем только на первом появлении карточки:
  // позже у неё уже есть состояние, и перезаписать его значит стереть
  // настройку, которую человек мог успеть сделать.
  entries.forEach(entry => {
    if (!entry.link) return;
    const { clip: c, key } = entry;
    if (!titleStyles.has(key)) {
      titleStyleActions.ensure(entry.link, c.title_profile || c.subtitle_style || 'tiktok_classic', c.title_style);
      titleStyles.copy(key, entry.link);
    }
    if (!colorGrades.has(key)) {
      const shared = colorGradeState(entry.link, c.color_grade);
      if (shared) colorGrades.set(key, shared);
    }
  });

  // Одна подпись на плитку и карточку: opts входит в неё, потому что место в
  // чужом топе приходит отдельным клипом позже, и узел, отрисованный до этого,
  // обязан пересобраться с бейджем. Место — тоже: после удаления клипа
  // соседи сдвигаются вверх. Тронутые узлы не пересобираются, им место
  // обновляет модель в том же React-корне.
  const cards: Loose[] = [];
  const tiles: Loose[] = [];
  const cardEntries = new Map<string, Loose>();
  for (const entry of entries) {
    if (!entry.key) { tiles.push(entry); continue; }   // заголовок группы — только в деке
    const { clip, rank, key, opts } = entry;
    cardEntries.set(key, entry);
    const sig = clipSignature(clip) + '|' + JSON.stringify(opts) + '|' + rank;
    prepareClipEditorState(clip, key, tr);
    cards.push({ key, sig, model: clipCardModel(clip, rank, tr, key, opts, wantVertical) });
    tiles.push({ key, sig, model: clipTileModel(clip, rank, tr, wantVertical, key, opts) });
  }
  // Добавления, которые ещё режутся, — заготовки в конце колоды. Карточек на
  // сцене у них нет: открывать пока нечего.
  const placeholders = pendingTiles(tr, clips);
  placeholders.forEach(entry => tiles.push(entry));
  // Удалили всё: пустая колода без слов выглядела бы поломкой.
  if (!cards.length && !placeholders.length && (runSnapshot.clips.length ||
      Array.from(clipDeletes.gone).some(k => k.startsWith(runSnapshot.jobId + ':')))) {
    tiles.push({ empty: t(tr, 'js_clips_all_deleted', 'Все клипы удалены') });
  }

  // Ширина колонки зависит от пропорции кадров, а она в прогоне одна на всех.
  // Считаем по большинству: даже когда 9:16 вышел не у каждого клипа, колонку
  // задаёт тот формат, которого в деке больше.

  // Панели карточки — её острова: reconcileClips снимает их вместе с ней.
  const fresh = reconcileClips($('clipsList') as HTMLElement, cards,
    { make: clipCardShellHost.make, dispose: clipCardShellHost.dispose });
  const freshKeys = new Set(fresh.map(card => card.dataset.clipKey));
  const liveKeys = new Set(cards.map(card => card.key));
  clipFileLinksStore.retain(liveKeys);
  clipTitleStore.retain(liveKeys);
  clipTitleProfileStore.retain(liveKeys);
  titleOverlayViewStore.retain(liveKeys);
  colorGrades.retain(liveKeys);
  colorPreviewStore.retain(liveKeys);
  musicLaneStore.retain(liveKeys);
  versionStore.retain(liveKeys);
  // A replaced, untouched card is a fresh server snapshot. A retained card
  // keeps its local edit; the ML copy follows the chat card for the same file.
  const colorBase = colorDefaults(titleStyleMetaStore.getSnapshot());
  if (colorBase) fresh.forEach(card => {
    const key = card.dataset.clipKey as string;
    const entry = cardEntries.get(key);
    if (!entry) return;
    const chatGrade = entry.opts.source === 'ml' && entry.opts.twin?.source === 'chat'
      ? colorGrades.get('chat-' + key.slice(3)) : null;
    colorGrades.set(key, chatGrade || {
      ...colorBase, ...parseColorGrade(entry.clip.color_grade),
    });
  });
  fresh.forEach(card => {
    const key = card.dataset.clipKey as string;
    const entry = cardEntries.get(key);
    if (!entry) return;
    const chatHistory = entry.opts.source === 'ml' && entry.opts.twin?.source === 'chat'
      ? versionStore.getSnapshot('chat-' + key.slice(3)) : null;
    const seed = versionStore.freshVersionSeed(
      Array.isArray(entry.clip.versions) ? entry.clip.versions : [],
      entry.clip.active_version ?? null, chatHistory);
    versionStore.reset(key, seed.versions, seed.activeVersion);
  });
  fresh.forEach(card => titleOverlayViewStore.reset(card.dataset.clipKey as string));
  // «Вернуть исходное видео» новой карточки — как сказал сервер (restorable).
  fresh.forEach(card => restoreStore.reset(card.dataset.clipKey as string, !!cardEntries.get(card.dataset.clipKey as string)?.clip.restorable));
  // Колоду рисует React (ClipDeck, порция 5.5б): модели плиток и порядок — сюда.
  deckStore.setItems(tiles.map(entry => entry.group ? { kind: 'group', group: entry.group }
    : entry.empty != null ? { kind: 'empty', text: entry.empty }
      : entry.pending ? { kind: 'pending', key: entry.key, sig: entry.sig, pending: entry.pending }
        : { kind: 'tile', key: entry.key, sig: entry.sig, model: entry.model }),
  deckOrientation(clips, isNativeVertical));
  // Окно идёт за заменой открытого клипа (follow) вместе с новым порядком.
  editorSession.replaceClips(cards.map(entry => entry.key), follow);
  const changedFiles = new Set<string>();
  cards.forEach(({ key, model }) => {
    const card = stageCard(key);
    if (!freshKeys.has(key) && clipCardShellHost.mediaChanged(card, model)) changedFiles.add(key);
    clipCardShellHost.update(card, model, { preserveMedia: !freshKeys.has(key) });
  });
  cards.forEach(({ key }) => syncClipHeaderState(stageCard(key), cardEntries.get(key),
    freshKeys.has(key), changedFiles.has(key)));
  cards.forEach(({ key }) => renderClipMedia(stageCard(key), cardEntries.get(key)));
  changedFiles.forEach(key => {
    const card = stageCard(key);
    const model = cards.find(entry => entry.key === key)?.model;
    if (!card || !model) return;
    colorPreviewStore.set(key, { bakedGrade: model.media.bakedGrade, cleanBase: false });
    exportUiStore.setLink(key, model.mainUrl, model.mainFmt);
    syncExportDetails(card);
    applyFootagePreview(card);
  });
  // Порядок и состав могли измениться, а сцена держит ключ: пересобранная
  // карточка приходит скрытой, и показать её заново обязан именно этот вызов.
  syncStage();
  syncManage();
  // Клип показанного на графике момента мог только что появиться — кнопка
  // «Открыть клип» в строке подробностей узнаёт об этом здесь.
  peakChartStore.clipsChanged();
  // Оформление заголовка применяется сразу после вставки: до этого карточка
  // показывала бы умолчания профиля вместо выбранного оформления. Уже стоящим
  // карточкам оно применено при их появлении — повторять нечего.
  fresh.forEach(card => {
    syncExportDetails(card);
    if (titleBurn.pending(runSnapshot.jobId, card.dataset.clipKey)) {
      setDownloadBusy(card, true);
      const input = card.querySelector<HTMLInputElement>('.clip__title-input');
      if (input) input.disabled = true;
    }
    if (card.dataset.clipKey === stageKey() && editorSession.getSnapshot().tab === 'music') fillMusicList(card);
    // Что вшито в файл — с первого появления карточки; пересобранная
    // карточка помнит прежнее (правки могли быть и не вшиты).
    const input = card.querySelector<HTMLInputElement>('.clip__title-input');
    if (input && !bakedDecor.has(input.dataset.clipId as string)) markBaked(card);
    applyColorPreview(card);
    // Вставка, выбранная для клипа раньше, видна в плеере сразу, а не после
    // открытия вкладки: «Вшить в MP4» вшил бы её, и человек должен это видеть.
    syncFootagePick(card);
  });
  // При позднем обновлении прогона выбранную карточку могли заменить целиком.
  // Плеер старой карточки больше не должен играть за закрытым DOM-узлом.
  const activeCard = stageCard(stageKey());
  const activePlayer = activeCard && activeCard.querySelector<HTMLVideoElement>('.clip__player');
  if (($('clipStage') as HTMLDialogElement | null)?.open && activePlayer && stageMedia.active !== activePlayer) {
    stageMedia.activate(activePlayer);
    applySubtitlePreview(activeCard);
  }
}
  return renderClips
}
