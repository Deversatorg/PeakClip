import { lazy, Suspense, useEffect } from 'react';
import Hero from '../components/Hero';
import Ticker from '../components/Ticker';
import How from '../components/How';
import Shorts from '../components/Shorts';
import RunTool from '../components/RunTool';
import { resolveRunFormVersion } from '../features/run/formVersion';
import { initLegacy } from '../legacy';

const RunForm = lazy(() => import('../features/run/RunForm'));
const runForm = resolveRunFormVersion();

function bootLegacy(version) {
  try {
    initLegacy({ runForm: version });
  } catch (e) {
    console.warn('Legacy init:', e);
  }
}

function ReactRunForm() {
  useEffect(() => bootLegacy('react'), []);
  return <RunForm />;
}

export default function LandingPage() {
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

    // The React form's clip stage must exist before its legacy island boots.
    if (runForm === 'legacy') bootLegacy('legacy');
  }, []);

  return (
    <>
      <Hero />
      <Ticker />
      <How />
      <Shorts />
      {runForm === 'react' ? <Suspense fallback={null}><ReactRunForm /></Suspense> : <RunTool />}
    </>
  );
}
