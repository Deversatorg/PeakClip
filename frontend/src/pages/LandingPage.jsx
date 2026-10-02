import { useEffect } from 'react';
import Hero from '../components/Hero';
import Ticker from '../components/Ticker';
import How from '../components/How';
import Shorts from '../components/Shorts';
import RunTool from '../components/RunTool';
import { initLegacy } from '../legacy';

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
    let legacy;
    try {
      legacy = initLegacy();
    } catch (e) {
      console.warn('Legacy init:', e);
    }
    return () => legacy?.dispose();
  }, []);

  return (
    <>
      <Hero />
      <Ticker />
      <How />
      <Shorts />
      <RunTool />
    </>
  );
}
