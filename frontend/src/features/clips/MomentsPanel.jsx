const NOOP_ACTIONS = { close() {}, pick(_button, _kind) {} }

/** «Свободные моменты»: загрузка, ошибка или список. Нажатия уходят странице
 *  (actions, 6.3в): закрыть панель, добавить момент или поставить вместо клипа.
 *  pick получает саму кнопку — по ней страница находит строку момента. */
export default function MomentsPanel({ view, actions = NOOP_ACTIONS }) {
  if (view.kind === 'loading') return <p className="clipmoments__note">{view.text}</p>
  if (view.kind === 'error') return <p className="clipmoments__note clipmoments__note--error">{view.text}</p>
  const { labels, rows, choices } = view
  return <>
    <div className="clipmoments__head">
      <h3 className="clipmoments__title">{labels.title}</h3>
      <button type="button" className="clipmoments__close" aria-label={labels.close}
        onClick={() => actions.close()}>×</button>
    </div>
    {rows.length ? <>
      <p className="clipmoments__note">{labels.note}</p>
      <ol className="clipmoments__list">
        {rows.map((row, index) => <li className="clipmoment" data-candidate-id={row.candidateId}
          key={`${row.candidateId}:${index}`}>
          <div className="clipmoment__top">
            <span className="clipmoment__time">{row.when}</span>
            <span className="clipmoment__strength" role="img" aria-label={row.strength} title={row.strength}>
              <span className="clipmoment__bar" style={{ width: `${row.share}%` }} />
            </span>
            {row.facts.map((fact, i) => <span className="clipmoment__fact" key={i}>{fact}</span>)}
          </div>
          {row.chat.length ? <ul className="clipmoment__chat">
            {row.chat.map((line, i) => <li key={i}>{line}</li>)}
          </ul> : null}
          <div className="clipmoment__actions">
            <button type="button" className="clipmoment__add"
              onClick={e => actions.pick(e.currentTarget, 'add')}>{labels.add}</button>
            {choices?.length ? <>
              <select className="clipmoment__target" aria-label={labels.target} defaultValue="">
                <option value="">{labels.instead}</option>
                {choices.map(choice => <option value={choice.key} key={choice.key}>{choice.label}</option>)}
              </select>
              <button type="button" className="clipmoment__replace"
                onClick={e => actions.pick(e.currentTarget, 'replace')}>{labels.replace}</button>
            </> : null}
          </div>
        </li>)}
      </ol>
    </> : <p className="clipmoments__note">{labels.empty}</p>}
  </>
}
