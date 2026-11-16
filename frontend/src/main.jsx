import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.jsx'
import { armMarkReveal } from './markReveal'
import { startSectionReveal } from './sectionReveal'

// До первой отрисовки: мазки под подписями разделов должны прорисоваться,
// а не мигнуть (см. markReveal.js).
armMarkReveal()

// Разделы .reveal проявляет приложение, а не редактор клипов: редактор на
// главной грузится только с заданием (см. sectionReveal.js).
startSectionReveal()

createRoot(document.getElementById('root')).render(
  <App />
)
