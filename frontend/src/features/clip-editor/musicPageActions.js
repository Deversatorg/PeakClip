/* Музыка живёт на странице: порты связывают её с прогоном и карточкой. */
import { MusicCatalogController } from './musicCatalogController'
import { musicLaneStore } from './musicLaneStore'
import { musicPanelStore } from './musicPanelStore'
import { MusicPlaybackAdapter } from '../../shared/media/musicPlayback'
import {
  MUSIC_DEFAULTS, musicPicks, restoreMusicPick as restoreStoredMusicPick,
  setMusicPick, persistMusicPick,
} from './musicPickStore'
import { createMusicLanePageActions } from './musicLanePageActions.js'

export function createMusicPageActions(ports) {
  let disposed = false
  const { stageCard, withCard, syncDownloadCta, currentTr, t, fetchJson,
    MUSIC_TRENDS_ENABLED, musicFragment, laneReady, previewSeconds,
    getStorage, copyName } = ports
const musicTracks = new Map();         // id -> трек из чарта или поиска
const musicCatalog = new MusicCatalogController({
  fetchTrends: () => fetchJson('/api/music/trends'),
  search: query => fetchJson('/api/music/search?q=' + encodeURIComponent(query)),
  onTracks: tracks => tracks.forEach(track => musicTracks.set(track.id, track)),
  onSyncSelection: key => {
    const card = stageCard(key);
    if (card && card.querySelector('.clip__music')) syncMusicPick(card);
  },
  onFlags: flags => {
    if (disposed) return
    musicBurnFlag = flags.burn;
    musicFullFlag = flags.full;
    musicPanelStore.setBurn(flags.burn);
  },
  chartHeading: () => t(currentTr(), 'js_music_chart', 'Сейчас популярно'),
  searchHeading: count => t(currentTr(), 'js_music_found', 'Найдено: {n}').replace('{n}', count),
});
const musicPlay = new MusicPlaybackAdapter({
  onStop: card => {
    if (!disposed && card) {
      musicLaneStore.set(card.dataset.clipKey, { solo: false, clipAt: null, trackAt: null });
    }
    if (!disposed) publishMusicPlay();
  },
  onFrame: syncLaneHead,
  onPreviewError: retryMusicPreview,
});
/* Что этот сервер разрешает сверх подсказки: вшить трек в MP4
   (PEAKCLIP_MUSIC_BURN) и взять полный трек вместо превью
   (PEAKCLIP_MUSIC_FULL) — оба только для личного просмотра, звук без
   лицензии. null — ещё не знаем: узнаём из ответа чарта, который грузится при
   первом открытии «Музыки». */
let musicBurnFlag = null;
let musicFullFlag = null;
const musicLaneActions = createMusicLanePageActions({
  alive: () => !disposed,
  previewSeconds,
  musicPlay, musicFullAllowed, fetchJson, currentTr, t,
  saveMusicPick, stopMusic, tryOnClip, soloFragment,
});

/* Что сейчас играет — панелям «Музыка» (musicPanelStore): «Слушать» в
   каталоге, «Примерить на клип». Сообщается, когда плеер заводится и
   останавливается. */
function publishMusicPlay() {
  musicPanelStore.setPlaying(musicPlay.mode, musicPlay.card?.dataset.clipKey ?? null, musicPlay.trackId);
}

const musicCatalogTimers = new Map();  // clip key -> delayed search

/* Вкладка «Музыка» карточки (features/clip-editor/musicPanels, порция 5.6.5в):
   панель знает ключ карточки, страница — плеер, память выбора и ленту. */
const musicPort = {
  catalog: musicCatalog,
  release: key => {
    clearTimeout(musicCatalogTimers.get(key));
    musicCatalogTimers.delete(key);
    musicCatalog.dispose(key);
  },
  query: (key, query) => {
    musicCatalog.setQuery(key, query);
    clearTimeout(musicCatalogTimers.get(key));
    musicCatalogTimers.set(key, setTimeout(() => musicCatalog.fill(key), 350));
  },
  more: key => { musicCatalog.fill(key, true); },
  pick: (key, trackId) => withCard(key, card => pickMusicTrack(card, trackId)),
  listen: (key, trackId) => withCard(key, card => listenTrack(card, trackId)),
  volume: (key, name, value) => withCard(key, card => changeMusicVolume(card, name, value)),
  fragment: (key, pick, commit) => withCard(key, card => applyFragment(card, pick, commit)),
  solo: key => withCard(key, soloFragment),
  tryOn: key => withCard(key, tryOnClip),
  copy: key => {
    const card = stageCard(key);
    return card ? copyMusicName(card) : Promise.resolve(false);
  },
  burn: (key, checked) => withCard(key, card => changeMusicBurn(card, checked)),
};

function musicBurnAllowed() {
  if (musicBurnFlag !== null) return Promise.resolve(musicBurnFlag);
  return musicCatalog.loadTrends().then(data => !!data.burn).catch(() => false);
}

function musicFullAllowed() {
  if (musicFullFlag !== null) return Promise.resolve(musicFullFlag);
  return musicCatalog.loadTrends().then(data => !!data.full).catch(() => false);
}

/* Что уходит в прожиг вместе с заголовком: выбранный трек и как его свести.
   null — звук клипа остаётся как есть. */
async function musicForBurn(card) {
  if (!MUSIC_TRENDS_ENABLED) return null;
  const pick = musicPicks.get(card.dataset.clipKey);
  if (!pick || pick.burn === false || !(await musicBurnAllowed())) return null;
  const f = musicFragment(card, pick);
  return { track_id: pick.id, source: pick.source === 'full' ? 'full' : 'preview',
           start: f.start, length: f.length, offset: f.offset,
           volume: Number(pick.volume), clip_volume: Number(pick.clipVolume) };
}

/* Ключ памяти — прогон и момент: тот же клип, открытый из истории или после
   перезагрузки, находит свой выбор. Собирается из данных клипа (clipCard ещё
   не вставил карточку) и из атрибутов карточки — одинаково. */
/* Выбор переживает перезагрузку и открытие клипа из истории: он нужен ровно
   тогда, когда человек уже выложил клип и ищет звук в приложении. */
function restoreMusicPick(domKey, runId, candidate) {
  try { restoreStoredMusicPick(getStorage(), domKey, runId, candidate); }
  catch { /* приватный режим — просто без памяти */ }
}

function saveMusicPick(card, pick) {
  const key = card.dataset.clipKey;
  setMusicPick(key, pick);
  // Звук, который уйдёт в прожиг, изменился — кнопка «Вшить и скачать» скажет об этом.
  syncDownloadCta(card);
  try { persistMusicPick(getStorage(), card.dataset.runId, card.dataset.candidate, key, pick); }
  catch { /* приватный режим */ }
}

/* ---- Выбор фрагмента: лента под рамкой ----
   Одна дорожка в масштабе клипа. Рамка клипа и красная черта пика реакции
   стоят на месте, под ними едет лента трека со столбиками громкости: что
   попало в рамку, то и звучит. Громкое место тянут под черту — и дроп ложится
   на момент. «Какой кусок трека» и «где он в клипе» решаются одним движением;
   раньше это были две дорожки с разным масштабом и две ручки на одну цель, а
   на клипе длиной с фрагмент нижняя не двигалась вовсе.

   Кислотная область — где музыка звучит в клипе; ручки по её краям подрезают
   вступление и уход. Полоска сверху — весь трек с окном выбранного куска: у
   трека на три минуты лента в девять раз шире рамки, и полоска переносит в
   другое место трека, не протаскивая ленту целиком.

   Выбор хранится как раньше: start — секунда трека, length — длина, offset —
   секунда клипа, где музыка вступает. Положение ленты — их разность:
   p = offset − start, секунда клипа, на которую приходится начало трека. */
/* Звук для ленты: полный трек, если сервер его даёт, иначе превью. Полный
   трек сервер в первый раз ищет и качает — секунд пять-пятнадцать; всё это
   время дорожка ждёт, а не показывает превью: секунды фрагмента у превью и у
   полного трека разные, и выбранное на превью пришлось бы выбросить.

   Фрагмент рассаживается заново, когда звук не тот, от которого он считан
   (был выбран на превью, а пришёл полный трек, или наоборот), и у нового
   выбора: дроп под пик, музыка на весь клип. */
async function loadLaneAudio(card, pick) {
  return musicLaneActions.loadLaneAudio(card, pick);
}

/* React owns the lane view and gestures. This adapter preserves the order of
   normalization, in-memory update, persistence and playback restart. */
function applyFragment(card, pick, commit) {
  musicLaneActions.applyFragment(card, pick, commit);
}
/* Бегущие черты: на дорожке — где сейчас клип, на полоске — где сейчас трек.
   При примерке клип идёт с разгона до вступления музыки, поэтому черта на
   дорожке — время клипа; при «Слушать фрагмент» клип стоит, и черта идёт по
   ленте вместе со звуком. Обновляется покадрово, пока звучит: timeupdate
   приходит четыре раза в секунду, и черта шла бы рывками. */
function syncLaneHead() {
  musicLaneActions.syncLaneHead();
}

function fillMusicList(card, showAll = false) {
  return musicCatalog.fill(card.dataset.clipKey, showAll);
}
function syncMusicPick(card) {
  const box = card.querySelector('.clip__music-pick');
  const pick = musicPicks.get(card.dataset.clipKey);
  if (box) {
    if (pick) {
      loadLaneAudio(card, pick);
    } else {
      // Выбор снят: тот же трек, выбранный снова, рассаживается заново.
      musicLaneStore.reset(card.dataset.clipKey);
    }
  }
}

/* Один плеер на всё окно: слушать один трек, пока примеряешь другой, — шум.
   Любая остановка клипа (пауза, конец, листание, закрытие окна) останавливает
   и трек и возвращает звук клипа — иначе музыка играла бы над пустым экраном. */
function stopMusic() {
  musicPlay.stop();
}

/* Подписанная ссылка на превью живёт около суток, а выбор хранится дольше.
   Протухла — один раз просим свежую и продолжаем с того же места. Полный
   трек отдаёт наш сервер, у него ссылка не протухает: там ошибка — просто стоп. */
async function retryMusicPreview() {
  const { audio, trackId } = musicPlay;
  if (!audio || !trackId || musicPlay.retried || musicPlay.full) { stopMusic(); return; }
  musicPlay.retried = true;
  try {
    const fresh = await fetchJson('/api/music/track/' + encodeURIComponent(trackId));
    if (!fresh.preview || musicPlay.trackId !== trackId) return;
    musicTracks.set(fresh.id, fresh);
    musicPicks.refreshPreview(fresh.id, fresh.preview);
    const at = audio.currentTime || 0;
    audio.src = fresh.preview;
    audio.currentTime = at;
    audio.play().catch(stopMusic);
  } catch {
    stopMusic();
  }
}

function listenTrack(card, trackId) {
  const track = musicTracks.get(trackId);
  musicPlay.listen({ card, trackId, url: track?.preview || '' });
  publishMusicPlay();
}

/* Звук, от которого считан фрагмент: полный трек с нашего сервера или превью
   Deezer. Пока лента грузится, играть нечего: секунды ещё не к чему привязать. */
function laneAudioUrl(card, pick) {
  if (!laneReady(card)) return '';
  const shape = musicLaneStore.getSnapshot(card.dataset.clipKey).shape;
  if (shape && shape.kind === 'full') return '/api/music/audio/' + encodeURIComponent(pick.id);
  return (musicTracks.get(pick.id) || {}).preview || pick.preview || '';
}

/* Завести плеер на фрагмент выбранного трека. mode — 'try' или 'solo'. */
function cueFragment(card, pick, mode, url, volume) {
  const f = musicFragment(card, pick);
  const audio = musicPlay.cue({ card, trackId: pick.id, mode, url,
    start: f.start, stopAt: f.start + f.length, volume, full: pick.source === 'full' });
  publishMusicPlay();
  if (mode !== 'try') musicLaneStore.set(card.dataset.clipKey, { solo: true });
  return { audio, f };
}

/* Послушать сам фрагмент, без клипа: так быстрее понять, тот ли кусок трека
   попал в рамку. Громкость — с ползунка «Громкость музыки», и двигать его
   можно прямо во время прослушивания (changeMusicVolume). */
function soloFragment(card) {
  const pick = musicPicks.get(card.dataset.clipKey);
  const same = musicPlay.mode === 'solo' && musicPlay.card === card;
  stopMusic();
  if (same || !pick) return;
  const url = laneAudioUrl(card, pick);
  if (!url) return;
  cueFragment(card, pick, 'solo', url, Number(pick.volume)).audio.play().catch(stopMusic);
}

function tryOnClip(card) {
  const pick = musicPicks.get(card.dataset.clipKey);
  const same = musicPlay.mode === 'try' && musicPlay.card === card;
  stopMusic();
  if (same || !pick) return;
  const url = laneAudioUrl(card, pick);
  if (!url) return;
  const { audio, f } = cueFragment(card, pick, 'try', url, Number(pick.volume));
  // Клип начинается за три секунды до вступления музыки: ждать полминуты,
  // пока дойдёт до места, незачем, а совсем без разгона вступление не слышно.
  const lead = Math.min(3, f.offset);
  musicPlay.tryOnPlayer({ card, player: card.querySelector('.clip__player'), audio,
    startAt: f.offset - lead, lead, clipVolume: Number(pick.clipVolume) });
}

async function copyMusicName(card) {
  const pick = musicPicks.get(card.dataset.clipKey);
  if (!pick) return false;
  try { await copyName(`${pick.artist} — ${pick.title}`); return true; }
  catch { return false; }
}

function pickMusicTrack(card, trackId) {
  const track = musicTracks.get(trackId);
  if (!track) return;
  const current = musicPicks.get(card.dataset.clipKey);
  // Звучал фрагмент прежнего выбора — под другой трек он уже не тот.
  if (musicPlay.card === card && (musicPlay.mode === 'try' || musicPlay.mode === 'solo')) stopMusic();
  if (current && current.id === track.id) {
    saveMusicPick(card, null);
  } else {
    // Новый трек наследует громкости прошлого выбора: человек их уже
    // подобрал под этот клип. Фрагмент — заново: у другого трека он свой, и
    // рассадит его лента, когда загрузит звук (loadLaneAudio).
    const keep = current ? { volume: current.volume, clipVolume: current.clipVolume } : {};
    saveMusicPick(card, { ...MUSIC_DEFAULTS, ...keep, id: track.id, artist: track.artist,
                          title: track.title, tiktok: track.tiktok, preview: track.preview });
  }
  syncMusicPick(card);
}

/* Громкость выбранного трека меняется на слух во время примерки и
   прослушивания фрагмента. Фрагмент по-прежнему выбирает лента (applyFragment). */
function changeMusicBurn(card, checked) {
  const pick = musicPicks.get(card.dataset.clipKey);
  if (!pick) return;
  pick.burn = checked;
  saveMusicPick(card, pick);
}

function changeMusicVolume(card, name, value) {
  const pick = musicPicks.get(card.dataset.clipKey);
  if (!pick) return;
  pick[name] = value;
  saveMusicPick(card, pick);
  syncMusicPick(card);
  // Звучит фрагмент этого клипа — громкость меняется на слух сразу: музыка и
  // при примерке, и при «Слушать фрагмент», звук клипа — только при примерке
  // (при прослушивании клип стоит).
  const playing = musicPlay.card === card ? musicPlay.mode : null;
  if (playing && name === 'volume') musicPlay.setMusicVolume(pick.volume);
  if (playing && name === 'clipVolume') musicPlay.setClipVolume(pick.clipVolume);
}

  function dispose() {
    if (disposed) return
    disposed = true
    for (const timer of musicCatalogTimers.values()) clearTimeout(timer)
    musicCatalogTimers.clear()
    musicCatalog.disposeAll()
    musicPlay.stop()
  }

  return { musicPort, musicPlay, musicForBurn, restoreMusicPick,
    saveMusicPick, fillMusicList, syncMusicPick, stopMusic,
    burnFlag: () => musicBurnFlag, dispose }
}
