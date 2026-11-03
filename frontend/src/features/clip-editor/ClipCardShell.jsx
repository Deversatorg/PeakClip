import { useSyncExternalStore } from 'react';
import ClipRating from './ClipRating.jsx';
import ConnectedClipTabs from './ConnectedClipTabs.jsx';
import RestoreButton from './RestoreButton.jsx';
import { CardColorPanel, CardFramePanel, CardSubtitlePanel, CardTitlePanel } from './cardPanels.jsx';
import { editorSession } from './editorSession';

/* Панели вкладок. Заголовок, цвет, кадр (порция 5.6.5а) и субтитры (5.6.5б)
   карточка рисует сама (cardPanels); в остальные хозяева legacy.js пока
   монтирует острова.
   Субтитры — у клипа со словами; без них панель объясняет, почему их нет. */
function panelContent(id, domKey, words, panels, actions) {
  if (id === 'title') return <div className="clip__title-mount" data-clip-seconds={panels.titleSeconds}>
    <CardTitlePanel domKey={domKey} clipSeconds={panels.titleSeconds} actions={actions} />
  </div>;
  if (id === 'subs') {
    if (words) return <div className="clip__subs-mount"><CardSubtitlePanel domKey={domKey} actions={actions} /></div>;
    return panels.subsWarning ? <div className="clip__style is-off">
      <p className="clip__panel-hint is-warn" style={{ color: '#ffaa40', padding: '12px 16px' }}>{`⚠ ${panels.subsWarning}`}</p>
    </div> : null;
  }
  if (id === 'color') return <div className="clip__color-mount"><CardColorPanel domKey={domKey} actions={actions} /></div>;
  if (id === 'frame') return <div className="clip__framing-mount"><CardFramePanel domKey={domKey} actions={actions} /></div>;
  return null;
}

/** Render the stable DOM hosts owned by the legacy clip editor. */
export default function ClipCardShell({
  domKey, mainUrl, mainFmt, words = false, tabs, onTabSelect = /** @type {((domKey: string, tab: string) => void) | null} */ (null),
  onTabClear = /** @type {((domKey: string, tab: string, button: HTMLButtonElement) => void) | null} */ (null),
  onRestore = /** @type {((domKey: string, button: HTMLButtonElement) => void) | null} */ (null),
  panelActions = /** @type {import('./clipCardModel').PanelActions | null} */ (null), hasExtras, rating, vote,
  music, footage, panels = /** @type {{ titleSeconds: string | number, subsWarning: string }} */ ({ titleSeconds: '', subsWarning: '' }), missingPanelText, restore = /** @type {{ visible: boolean, label: string } | null} */ (null),
}) {
  // Открытая вкладка — одна на окно (editorSession): у карточки её может не быть.
  const tab = useSyncExternalStore(editorSession.subscribe, () => editorSession.getSnapshot().tab);
  return <>
    <div className="clip__body">
      <div className="clip__media-mount" />
      <div className="clip__info">
        <div className="clip__head-mount" />
        <div className="clip__tabs-mount">
          <ConnectedClipTabs domKey={domKey} tabs={tabs} onSelect={onTabSelect} onClear={onTabClear} />
        </div>
        {tabs.map(({ id }) => <div className="clip__panel" role="region"
          data-tab={id} id={`clippanel-${domKey}-${id}`}
          aria-labelledby={`cliptab-${domKey}-${id}`} hidden={id !== tab} key={id}>
          {id === 'music' ? <div className="clip__style clip__music" data-clip-id={domKey}
            data-duration={music.duration} data-peak={music.peak ?? ''}>
            <div className="clip__panel-head"><p className="clip__panel-hint">{music.hint}</p></div>
            {music.peak == null ? null : <p className="clip__music-peak"><b>{music.peakClock}</b>
              <span>{music.peakLabel}</span></p>}
            <div className="clip__music-pick" hidden>
              <div className="clip__music-pick-header-mount" />
              <div className="clip__grid clip__music-set"><div className="clip__music-lane-mount" /></div>
              <div className="clip__music-pick-actions-mount" />
            </div>
            <div className="clip__music-catalog-mount" />
          </div> : id === 'footage' ? <div className="clip__style clip__footpanel"
            data-clip-id={domKey} data-vertical={footage.vertical ? '1' : '0'}>
            {footage.vertical ? <>
              <div className="clip__panel-head"><p className="clip__panel-hint">{footage.hint}</p></div>
              <div className="clip__foot-pick-mount" />
              <p className="clip__foot-state" aria-live="polite" />
              <div className="clip__foot-catalog-mount" />
            </> : <p className="clip__panel-empty">{footage.noVertical}</p>}
          </div> : panelContent(id, domKey, words, panels, panelActions) ?? <p className="clip__panel-empty">{missingPanelText}</p>}
        </div>)}
        {hasExtras || rating ? <div className="clip__extra">
          <div className="clip__extra-mount" />
          {rating ? <ClipRating domKey={domKey} rating={rating} /> : null}
        </div> : null}
        {vote ? <div className="clip__vote-mount" /> : null}
        <footer className="clip__foot">
          <div className="clip__title-status" aria-live="polite" />
          <div className="clip__export-mount" data-href={mainUrl} data-fmt={mainFmt} />
          {/* Видна по версиям клипа (restoreStore): первый щелчок спрашивает, второй возвращает. */}
          {restore ? <RestoreButton domKey={domKey} label={restore.label} onRestore={onRestore} /> : null}
        </footer>
      </div>
    </div>
  </>
}
