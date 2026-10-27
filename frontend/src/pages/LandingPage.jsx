import { lazy, Suspense, useEffect, useState } from 'react';
import Hero from '../components/Hero';
import Ticker from '../components/Ticker';
import How from '../components/How';
import Shorts from '../components/Shorts';
import RunTool from '../components/RunTool';
import { resolveRunFormVersion } from '../features/run/formVersion';

const RunForm = lazy(() => import('../features/run/RunForm'));
const runForm = resolveRunFormVersion();

export default function LandingPage() {
  const [legacyReady, setLegacyReady] = useState(false);
  useEffect(() => {
    // 1. Ensure document.body has data-src="twitch"
    if (!document.body.dataset.src) {
      document.body.dataset.src = 'twitch';
    }

    // 2. Apply saved language or default to 'ru'
    if (typeof window !== 'undefined' && window.setLanguage) {
      const savedLang = localStorage.getItem('ui_lang') || 'ru';
      window.setLanguage(savedLang);
    }

    // The legacy form still boots on entry. React loads the editor only when
    // there is a job to render; resultsPort buffers snapshots until then.
    if (runForm !== 'legacy') return;
    let mounted = true;
    import('../legacy').then(({ initLegacy }) => {
      if (!mounted) return;
      initLegacy({ runForm: 'legacy' });
      setLegacyReady(true);
    }).catch((error) => console.warn('Legacy init:', error));
    return () => { mounted = false; };
  }, []);

  return (
    <>
      <Hero />
      <Ticker />
      <How />
      <Shorts />
      {runForm === 'react' ? <Suspense fallback={null}><RunForm /></Suspense> : <RunTool ready={legacyReady} />}
    </>
  );
}
