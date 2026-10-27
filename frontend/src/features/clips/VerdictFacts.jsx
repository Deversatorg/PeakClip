/** Строка фактов итога (.vfact в index.css): подпись тише, значение ярче. */
export default function VerdictFacts({ facts }) {
  return facts.map((f, index) => <span key={index}
    className={`vfact${f.warn ? ' vfact--warn' : ''}${f.extra ? ' ' + f.extra : ''}`}>
    {f.label ? <span className="vfact__k">{f.label}</span> : null}
    {f.value ? <b>{f.value}</b> : null}
  </span>)
}
