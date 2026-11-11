import { lazy, Suspense, useEffect } from 'react';
import Hero from '../components/Hero';
import Ticker from '../components/Ticker';
import How from '../components/How';
import Shorts from '../components/Shorts';

const RunForm = lazy(() => import('../features/run/RunForm'));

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
  }, []);

  return (
    <>
      <Hero />
      <Ticker />
      <How />
      <Shorts />
      <Suspense fallback={null}><RunForm /></Suspense>
    </>
  );
}
