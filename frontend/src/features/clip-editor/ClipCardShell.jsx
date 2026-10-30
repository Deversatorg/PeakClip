/** Render the stable DOM hosts owned by the legacy clip editor. */
export default function ClipCardShell({
  domKey, mainUrl, mainFmt, tabs, activeTab, hasExtras, rating, vote,
  music, footage, missingPanelText, restore = /** @type {{ visible: boolean, label: string } | null} */ (null),
}) {
  return <>
    <div className="clip__body">
      <div className="clip__media-mount" />
      <div className="clip__info">
        <div className="clip__head-mount" />
        <div className="clip__tabs-mount" />
        {tabs.map(({ id, content }) => <div className="clip__panel" role="region"
          data-tab={id} id={`clippanel-${domKey}-${id}`}
          aria-labelledby={`cliptab-${domKey}-${id}`} hidden={id !== activeTab} key={id}>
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
          </div> : content ?? <p className="clip__panel-empty">{missingPanelText}</p>}
        </div>)}
        {hasExtras || rating ? <div className="clip__extra">
          <div className="clip__extra-mount" />
          {rating ? <div className="clip__rating dev-only" data-candidate={rating.candidate}
            data-version={rating.version}>
            <p className="clip__rating-label">{rating.question}</p>
            <div className="clip__rating-actions" role="radiogroup" aria-label={rating.question}>
              {rating.grades.map(({ value, label }) => <label className="clip__grade" key={value}>
                <input className="vh" type="radio" name={`grade-${domKey}`} value={value} />
                <span>{label}</span>
              </label>)}
            </div>
            <p className="clip__rating-hint">{rating.hint}{rating.optional ? ` ${rating.optional}` : null}</p>
            <div className="clip__rating-status" aria-live="polite" />
          </div> : null}
        </div> : null}
        {vote ? <div className="clip__vote-mount" /> : null}
        <footer className="clip__foot">
          <div className="clip__title-status" aria-live="polite" />
          <div className="clip__export-mount" data-href={mainUrl} data-fmt={mainFmt} />
          {/* legacy.js показывает и прячет её по версиям клипа (syncRestore). */}
          {restore ? <button type="button" className={`btn btn--sm btn--ghost clip__restore${restore.visible ? '' : ' hidden'}`}
            data-clip-id={domKey}>{restore.label}</button> : null}
        </footer>
      </div>
    </div>
  </>
}
