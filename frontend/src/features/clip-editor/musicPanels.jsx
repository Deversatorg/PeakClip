import { useCallback, useEffect, useSyncExternalStore } from 'react';
import { clipDuration, clipPeak } from '../../shared/media/musicLane';
import ConnectedMusicCatalog from './ConnectedMusicCatalog';
import { ConnectedMusicPickActions, ConnectedMusicPickHeader } from './ConnectedMusicSelection';
import MusicLane from './MusicLane';
import { musicLaneStore } from './musicLaneStore';
import { musicPanelStore } from './musicPanelStore';
import { musicPicks } from './musicPickStore';

/* Вкладка «Музыка» карточки (порция 5.6.5в). Раньше legacy.js монтировал в неё
   острова (renderMusicLane, renderMusicSelection, renderMusicCatalog) и
   перерисовывал их после прослушивания, примерки, остановки и правки выбора;
   теперь панель рисует сама карточка. Выбранный трек — из musicPicks, звук и
   флаг сервера — из musicPanelStore, лента — из musicLaneStore. Что значит
   щелчок (плеер один на окно, выбор помнится, фрагмент рассаживается) — у
   страницы, через port.

   @typedef {import('./clipCardModel').MusicPort} MusicPort */

function usePick(domKey) {
  const subscribe = useCallback(listener => musicPicks.subscribe(domKey, listener), [domKey]);
  const read = useCallback(() => musicPicks.getSnapshot(domKey), [domKey]);
  return useSyncExternalStore(subscribe, read, read);
}

/** Каталог: чарт и поиск. Снятая карточка забывает свой поиск. */
function CardMusicCatalog({ domKey, port }) {
  port.catalog.ensure(domKey);
  useEffect(() => () => port.release(domKey), [port, domKey]);
  const pick = usePick(domKey);
  const sound = useSyncExternalStore(musicPanelStore.subscribe, musicPanelStore.getSnapshot);
  return <ConnectedMusicCatalog controller={port.catalog} domKey={domKey}
    pickedId={pick?.id || null} playingId={sound.mode === 'listen' ? sound.trackId : null}
    onQueryChange={query => port.query(domKey, query)}
    onShowMore={() => port.more(domKey)}
    onPick={trackId => port.pick(domKey, trackId)}
    onListen={trackId => port.listen(domKey, trackId)} />;
}

/** Выбранный трек: громкости, лента фрагмента, примерка, вшивание. */
function CardMusicPick({ domKey, music, port }) {
  const pick = usePick(domKey);
  const sound = useSyncExternalStore(musicPanelStore.subscribe, musicPanelStore.getSnapshot);
  return <div className="clip__music-pick" hidden={!pick}>
    <div className="clip__music-pick-header-mount">
      <ConnectedMusicPickHeader store={musicPicks} domKey={domKey}
        onVolumeChange={(name, value) => port.volume(domKey, name, value)} />
    </div>
    <div className="clip__grid clip__music-set"><div className="clip__music-lane-mount">
      <MusicLane domKey={domKey} picks={musicPicks} lanes={musicLaneStore}
        clipLen={clipDuration(music.duration)} peak={clipPeak(music.peak == null ? '' : String(music.peak))}
        onChange={(next, commit) => port.fragment(domKey, next, commit)}
        onSolo={() => port.solo(domKey)} />
    </div></div>
    <div className="clip__music-pick-actions-mount">
      <ConnectedMusicPickActions store={musicPicks} domKey={domKey} burnAllowed={sound.burn === true}
        trying={sound.mode === 'try' && sound.key === domKey}
        onTry={() => port.tryOn(domKey)} onCopy={() => port.copy(domKey)}
        onBurnChange={checked => port.burn(domKey, checked)} />
    </div>
  </div>;
}

/** Панель «Музыка»: подсказка, пик реакции, выбранный трек и каталог. */
export function CardMusicPanel({ domKey, music, port = /** @type {MusicPort | null} */ (null) }) {
  return <div className="clip__style clip__music" data-clip-id={domKey}
    data-duration={music.duration} data-peak={music.peak ?? ''}>
    <div className="clip__panel-head"><p className="clip__panel-hint">{music.hint}</p></div>
    {music.peak == null ? null : <p className="clip__music-peak"><b>{music.peakClock}</b>
      <span>{music.peakLabel}</span></p>}
    {port ? <>
      <CardMusicPick domKey={domKey} music={music} port={port} />
      <div className="clip__music-catalog-mount"><CardMusicCatalog domKey={domKey} port={port} /></div>
    </> : <>
      <div className="clip__music-pick" hidden />
      <div className="clip__music-catalog-mount" />
    </>}
  </div>;
}
