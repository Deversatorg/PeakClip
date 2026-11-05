import { useSyncExternalStore } from 'react';
import ClipRating from './ClipRating.jsx';
import ClipHeader from './ClipHeader.jsx';
import ClipExtras from './ClipExtras.jsx';
import ClipVote from '../../pages/profile/ClipVote.jsx';
import ConnectedClipTabs from './ConnectedClipTabs.jsx';
import RestoreButton from './RestoreButton.jsx';
import { CardColorPanel, CardFramePanel, CardSubtitlePanel, CardTitlePanel } from './cardPanels.jsx';
import { CardFootagePanel } from './footagePanels.jsx';
import { CardMusicPanel } from './musicPanels.jsx';
import { useEditorSession } from './editorSession';
import ClipMedia from './ClipMedia.jsx';
import ConnectedExportControls from './ConnectedExportControls.jsx';

/* Панели вкладок карточка рисует сама: заголовок, цвет, кадр (порция 5.6.5а),
   субтитры (5.6.5б), музыку (5.6.5в, musicPanels) и вставку (5.6.5г,
   footagePanels).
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
  panelActions = /** @type {import('./clipCardModel').PanelActions | null} */ (null),
  musicPort = /** @type {import('./clipCardModel').MusicPort | null} */ (null),
  footagePort = /** @type {import('./clipCardModel').FootagePort | null} */ (null), hasExtras, rating, vote,
  header = null, extras = null, voteView = null, media = null, exportControls = null,
  music, footage, panels = /** @type {{ titleSeconds: string | number, subsWarning: string }} */ ({ titleSeconds: '', subsWarning: '' }), missingPanelText, restore = /** @type {{ visible: boolean, label: string } | null} */ (null),
}) {
  const editorSession = useEditorSession();
  // Открытая вкладка — одна на окно: у карточки её может не быть.
  const tab = useSyncExternalStore(editorSession.subscribe, () => editorSession.getSnapshot().tab);
  return <>
    <div className="clip__body">
      <div className="clip__media-mount">{media ? <ClipMedia domKey={domKey} {...media} /> : null}</div>
      <div className="clip__info">
        <div className="clip__head-mount">{header ? <ClipHeader {...header} /> : null}</div>
        <div className="clip__tabs-mount">
          <ConnectedClipTabs domKey={domKey} tabs={tabs} onSelect={onTabSelect} onClear={onTabClear} />
        </div>
        {tabs.map(({ id }) => <div className="clip__panel" role="region"
          data-tab={id} id={`clippanel-${domKey}-${id}`}
          aria-labelledby={`cliptab-${domKey}-${id}`} hidden={id !== tab} key={id}>
          {id === 'music' ? <CardMusicPanel domKey={domKey} music={music} port={musicPort} /> : id === 'footage' ? <CardFootagePanel domKey={domKey} footage={footage} port={footagePort} />
            : panelContent(id, domKey, words, panels, panelActions) ?? <p className="clip__panel-empty">{missingPanelText}</p>}
        </div>)}
        {hasExtras || rating ? <div className="clip__extra">
          <div className="clip__extra-mount">{extras ? <ClipExtras {...extras} domKey={domKey} /> : null}</div>
          {rating ? <ClipRating domKey={domKey} rating={rating} /> : null}
        </div> : null}
        {vote ? <div className="clip__vote-mount">{voteView ? <ClipVote {...voteView} /> : null}</div> : null}
        <footer className="clip__foot">
          <div className="clip__title-status" aria-live="polite" />
          <div className="clip__export-mount" data-href={mainUrl} data-fmt={mainFmt}>
            {exportControls ? <ConnectedExportControls {...exportControls} /> : null}
          </div>
          {/* Видна по версиям клипа (restoreStore): первый щелчок спрашивает, второй возвращает. */}
          {restore ? <RestoreButton domKey={domKey} label={restore.label} onRestore={onRestore} /> : null}
        </footer>
      </div>
    </div>
  </>
}
