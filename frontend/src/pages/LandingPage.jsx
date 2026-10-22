import { useEffect } from 'react';
import Hero from '../components/Hero';
import Ticker from '../components/Ticker';
import How from '../components/How';
import Shorts from '../components/Shorts';
import RunTool from '../components/RunTool';
import RunForm from '../features/run/RunForm';
import { resolveRunFormVersion } from '../features/run/formVersion';
import { initLegacy } from '../legacy';

const runForm = resolveRunFormVersion();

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

    // 3. Boot legacy form handlers and studio previews
    try {
      initLegacy({ runForm });
    } catch (e) {
      console.warn('Legacy init:', e);
    }
  }, []);

  return (
    <>
      <Hero />
      <Ticker />
      <How />
      <Shorts />
      {runForm === 'react' ? <RunForm /> : <RunTool />}
    </>
  );
}
