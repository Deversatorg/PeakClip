/** Contents of a deck placeholder for a clip that is still being cut. */
export default function PendingTile({ vertical, label }) {
  return <>
    <span className={`cliptile__frame cliptile__frame--${vertical ? 'v' : 'h'}`}>
      <span className="cliptile__spinner" aria-hidden="true" />
    </span>
    <span className="cliptile__body">
      <span className="cliptile__name">{label}</span>
    </span>
  </>
}
