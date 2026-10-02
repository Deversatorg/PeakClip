import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.jsx'
import { armMarkReveal } from './markReveal'

// До первой отрисовки: мазки под подписями разделов должны прорисоваться,
// а не мигнуть (см. markReveal.js).
armMarkReveal()

createRoot(document.getElementById('root')).render(
  <App />
)
