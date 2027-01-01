import './loading.css'

// Reserve space within the pending panel. The surrounding controls stay usable.
export function Loading({
  label,
  variant = 'rows',
}: {
  label: string
  variant?: 'rows' | 'cards' | 'chart' | 'page'
}) {
  const rows = variant === 'rows' || variant === 'page'
  const cards = variant === 'cards' || variant === 'page'
  return (
    <div className="stn-loading" role="status" data-layout={variant}>
      <span className="stn-loading-label">{label}</span>
      {cards && (
        <div className="stn-placeholder-cards" aria-hidden="true">
          <i />
          <i />
          <i />
        </div>
      )}
      {rows && (
        <div className="stn-placeholder-rows" aria-hidden="true">
          <i />
          <i />
          <i />
          <i />
        </div>
      )}
      {variant === 'chart' && <div className="stn-placeholder-plot" aria-hidden="true" />}
    </div>
  )
}
