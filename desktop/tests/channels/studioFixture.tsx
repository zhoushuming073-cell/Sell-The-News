import { createRoot } from 'react-dom/client'
import '../../src/style.css'
import brand from '../../src/brand.svg'
import Reversal from '../../src/reversal/Reversal'

createRoot(document.getElementById('root')!).render(
  <div className="app">
    <header className="app-bar">
      <div className="wordmark">
        <img src={brand} width="20" height="20" />
        <span>Sell the News</span>
      </div>
      <nav aria-label="主导航">
        {['行情', '回测', '研究', '反转'].map((label) => (
          <button key={label} aria-current={label === '反转' ? 'page' : undefined}>
            {label}
          </button>
        ))}
      </nav>
    </header>
    <div className="workspace-surface" data-workspace="reversal">
      <Reversal
        toLab={(v) => (document.body.dataset.lab = v)}
        active
        watch={['MRNA', 'NVDA', 'MSFT']}
        ticker="MRNA"
        cutoff=""
        red={false}
      />
    </div>
  </div>,
)
