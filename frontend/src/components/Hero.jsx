import { useState, useEffect } from 'react';
import HeroDeco from './HeroDeco';
import HeroStage from './HeroStage';

export default function Hero() {
  const [platform, setPlatform] = useState(() => {
    return (typeof document !== 'undefined' && document.body.dataset.src) || 'twitch';
  });

  // Keep body[data-src] in sync so CSS rules (.src--tw / .src--yt) apply across whole page
  useEffect(() => {
    document.body.dataset.src = platform;
  }, [platform]);

  // Listen to platform changes triggered by other components (like RunTool form)
  useEffect(() => {
    const handlePlatformSync = (e) => {
      if (e.target && e.target.name === 'platform' && e.target.checked) {
        setPlatform(e.target.value);
      }
    };
    const handleCustomPlatformSync = (e) => {
      if (e.detail && e.detail.platform) {
        setPlatform(e.detail.platform);
      }
    };
    document.addEventListener('change', handlePlatformSync);
    window.addEventListener('peakclip:platform', handleCustomPlatformSync);

    // Also expose global setter if legacy or external scripts invoke it
    window.setPageSource = (src, syncForm) => {
      setPlatform(src);
      document.body.dataset.src = src;
      if (syncForm) {
        const radio = document.querySelector(`input[name="platform"][value="${src}"]`);
        if (radio && !radio.checked) {
          radio.checked = true;
          radio.dispatchEvent(new Event('change', { bubbles: true }));
        }
      }
    };

    return () => {
      document.removeEventListener('change', handlePlatformSync);
      window.removeEventListener('peakclip:platform', handleCustomPlatformSync);
    };
  }, []);

  const handleLeverClick = (newSrc) => {
    setPlatform(newSrc);
    document.body.dataset.src = newSrc;

    // Sync form radio button if present
    const radio = document.querySelector(`input[name="platform"][value="${newSrc}"]`);
    if (radio && !radio.checked) {
      radio.checked = true;
      radio.dispatchEvent(new Event('change', { bubbles: true }));
    }
  };

  return (
    <section className="hero">
      <div className="shell hero__intro">
        <div className="hero__top">
          <h1>
            <span data-i18n="hero_h1_1">Из трёх часов записи — </span>
            <em data-i18n="hero_h1_2">три клипа</em>
            <span data-i18n="hero_h1_3">. Момент выбираете не вы, а зрители</span>
          </h1>
          <p className="lede" data-i18n="hero_lede">
            Вставьте ссылку на запись Twitch или Kick либо видео с YouTube. Peakclip находит места,
            где зрители среагировали сильнее всего, вырезает их по границам фраз и отдаёт готовые
            вертикальные клипы с субтитрами. Ничего не выгружается в облако — всё считается на вашей машине.
          </p>

          {/* Рубильник источника */}
          <div className="lever" role="group" aria-label="Источник видео" data-i18n-aria="aria_lever">
            <button
              type="button"
              className="lever__key"
              data-src="twitch"
              aria-pressed={platform === 'twitch'}
              onClick={() => handleLeverClick('twitch')}
            >
              <span className="lever__led" aria-hidden="true"></span>
              <span className="lever__name">
                <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
                  <path d="M1 1h18v12l-4 4h-4l-3.5 3.5V17H1z" fill="currentColor" />
                  <rect x="7.5" y="4.5" width="2" height="6" fill="#08080a" />
                  <rect x="12" y="4.5" width="2" height="6" fill="#08080a" />
                </svg>
                <span>Twitch</span>
              </span>
              <span className="lever__what" data-i18n="lever_tw">
                Момент по всплеску чата
              </span>
            </button>

            <button
              type="button"
              className="lever__key"
              data-src="kick"
              aria-pressed={platform === 'kick'}
              onClick={() => handleLeverClick('kick')}
            >
              <span className="lever__led" aria-hidden="true"></span>
              <span className="lever__name">
                <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
                  <path d="M2 2h5v6l5-6h6l-7 8 7 8h-6l-5-6v6H2z" fill="currentColor" />
                </svg>
                <span>Kick</span>
              </span>
              <span className="lever__what" data-i18n="lever_kick">Момент по всплеску чата</span>
            </button>

            <button
              type="button"
              className="lever__key"
              data-src="youtube"
              aria-pressed={platform === 'youtube'}
              onClick={() => handleLeverClick('youtube')}
            >
              <span className="lever__led" aria-hidden="true"></span>
              <span className="lever__name">
                <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
                  <rect x="0.5" y="3" width="19" height="14" rx="4.5" fill="currentColor" />
                  <path d="M8 6.5l5.5 3.5L8 13.5z" fill="#08080a" />
                </svg>
                <span>YouTube</span>
              </span>
              <span className="lever__what" data-i18n="lever_yt">
                Момент по пикам перемоток
              </span>
            </button>
          </div>
        </div>

        {/* Стена кандидатов */}
        <HeroDeco />
      </div>

      <div className="shell">
        {/* Живой прогон */}
        <HeroStage platform={platform} />

        <div className="hero__cta">
          <a className="btn" href="#run">
            <span className="src--tw" data-i18n="hero_btn_run_tw">Нарезать стрим</span>
            <span className="src--kick" data-i18n="hero_btn_run_kick">Нарезать запись Kick</span>
            <span className="src--yt" data-i18n="hero_btn_run_yt">Нарезать видео</span>
          </a>
          <a className="btn btn--ghost" href="#how" data-i18n="hero_btn_how">
            Как он выбирает
          </a>
        </div>

        <div className="hero__facts">
          <div className="fact">
            <div className="fact__n">100%</div>
            <div className="fact__t">
              <span className="src--tw" data-i18n="fact1_desc_tw">
                чата 3,5-часового VOD — примерно за минуту сканирования
              </span>
              <span className="src--kick" data-i18n="fact1_desc_kick">архивного чата Kick — до поиска лучших моментов</span>
              <span className="src--yt" data-i18n="fact1_desc_yt">
                графика перемоток — читается целиком, без сэмплирования
              </span>
            </div>
          </div>
          <div className="fact">
            <div className="fact__n" data-i18n="fact2_val">~6 сек</div>
            <div className="fact__t" data-i18n="fact2_desc">
              повторный прогон: скан лежит в кэше и не качается заново
            </div>
          </div>
          <div className="fact">
            <div className="fact__n" data-i18n="fact3_val">0 догадок</div>
            <div className="fact__t">
              <span className="src--tw" data-i18n="fact3_desc_tw">
                момент выбирает z-score всплеска чата, а не пересказ транскрипта
              </span>
              <span className="src--kick" data-i18n="fact3_desc_kick">момент выбирает всплеск чата в записи Kick</span>
              <span className="src--yt" data-i18n="fact3_desc_yt">
                момент выбирает пик перемоток, а не пересказ транскрипта
              </span>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
