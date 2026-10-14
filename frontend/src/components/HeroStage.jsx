import { useState, useEffect, useRef, useMemo } from 'react';

const BARS = 84;
const PEAK_AT = Math.round(BARS * 0.58); // 58% - where window and timestamp are aligned

const PHASES = [
  { ph: 1, ms: 2400 },
  { ph: 2, ms: 1500 },
  { ph: 3, ms: 1600 },
  { ph: 4, ms: 3200 },
];

const CLIPS = {
  twitch: { src: '/demo/hero-twitch.mp4', poster: '/demo/hero-twitch.jpg' },
  youtube: { src: '/demo/hero-youtube.mp4', poster: '/demo/hero-youtube.jpg' },
};

function heightAt(i, isYoutube) {
  const d = i - PEAK_AT;
  const peak = 78 * Math.exp(-(d * d) / 26);
  const base = 15 + 7 * Math.sin(i / 2.7) + 4 * Math.sin(i / 1.3);
  const chat = Math.max(8, base + peak);
  const wide = 62 * Math.exp(-(d * d) / 90);
  const replay = Math.max(14, 24 + 6 * Math.sin(i / 4.1) + wide);
  const val = isYoutube ? replay : chat;
  return Math.min(100, Math.max(0, val));
}

export default function HeroStage({ platform = 'twitch' }) {
  const stageRef = useRef(null);
  const wideVidRef = useRef(null);
  const vertVidRef = useRef(null);
  const [phase, setPhase] = useState(0);
  const [noVideo, setNoVideo] = useState(false);

  // Pre-calculate 84 timeline bar heights
  const bars = useMemo(() => {
    const isYt = platform === 'youtube';
    return Array.from({ length: BARS }, (_, i) => ({
      height: `${heightAt(i, isYt)}%`,
      isPeak: Math.abs(i - PEAK_AT) <= 3,
    }));
  }, [platform]);

  // Video switching: explicitly set v.src, poster, and call load() + play()
  useEffect(() => {
    const clip = CLIPS[platform] || CLIPS.twitch;
    setNoVideo(false);

    const vids = [wideVidRef.current, vertVidRef.current];
    vids.forEach((v) => {
      if (!v) return;
      v.pause();
      const srcEl = v.querySelector('source');
      if (srcEl) {
        srcEl.setAttribute('src', clip.src);
      }
      v.src = clip.src;
      v.setAttribute('poster', clip.poster);
      v.load();
      const p = v.play();
      if (p && p.catch) p.catch(() => {});
    });
  }, [platform]);

  // Expose global heroStageReset for legacy compatibility
  useEffect(() => {
    window.heroStageReset = () => {
      const activePlatform = (typeof document !== 'undefined' && document.body.dataset.src) || platform;
      const clip = CLIPS[activePlatform] || CLIPS.twitch;
      setNoVideo(false);
      [wideVidRef.current, vertVidRef.current].forEach((v) => {
        if (!v) return;
        v.pause();
        const srcEl = v.querySelector('source');
        if (srcEl) srcEl.setAttribute('src', clip.src);
        v.src = clip.src;
        v.setAttribute('poster', clip.poster);
        v.load();
        const p = v.play();
        if (p && p.catch) p.catch(() => {});
      });
      setPhase(0);
    };
    return () => {
      delete window.heroStageReset;
    };
  }, [platform]);

  // Handle phase progression and seek on phase 4
  useEffect(() => {
    if (phase === 4 && vertVidRef.current && vertVidRef.current.duration) {
      try {
        vertVidRef.current.currentTime = Math.min(
          6,
          Math.max(0, vertVidRef.current.duration - 1)
        );
      } catch (e) {
        // ignore seek error
      }
    }
  }, [phase]);

  // Run the 4-phase cycle, resetting cleanly on platform change
  useEffect(() => {
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduced) {
      setPhase(4);
      return;
    }

    let phaseIndex = 0;
    let timer = null;
    let isRunning = false;

    // Reset phase immediately to 0 so indicator and playhead reset smoothly
    setPhase(0);

    function step() {
      const p = PHASES[phaseIndex];
      setPhase(p.ph);

      timer = setTimeout(() => {
        phaseIndex++;
        if (phaseIndex >= PHASES.length) {
          phaseIndex = 0;
          setPhase(0); // instant reset
          timer = setTimeout(step, 500);
          return;
        }
        step();
      }, p.ms);
    }

    function start() {
      if (isRunning) return;
      isRunning = true;
      [wideVidRef.current, vertVidRef.current].forEach((v) => {
        if (v && v.paused) v.play().catch(() => {});
      });
      // Start after brief delay like index.html (260ms)
      timer = setTimeout(step, 260);
    }

    function stop() {
      isRunning = false;
      clearTimeout(timer);
      [wideVidRef.current, vertVidRef.current].forEach((v) => {
        if (v && !v.paused) v.pause();
      });
    }

    let observer = null;
    if (stageRef.current && 'IntersectionObserver' in window) {
      observer = new IntersectionObserver(
        (entries) => {
          entries.forEach((e) => {
            if (e.isIntersecting) {
              start();
            } else {
              stop();
            }
          });
        },
        { threshold: 0.25 }
      );
      observer.observe(stageRef.current);
    } else {
      start();
    }

    return () => {
      stop();
      if (observer) observer.disconnect();
    };
  }, [platform]);

  return (
    <div
      className={`stage${noVideo ? ' no-video' : ''}`}
      id="stage"
      data-ph={String(phase)}
      ref={stageRef}
    >
      <div className="stage__steps" aria-hidden="true">
        <span className="rstep" data-ph="1">
          <b>01</b>
          <span data-i18n="run_step1">Читаем сигнал зрителей</span>
        </span>
        <span className="rstep" data-ph="2">
          <b>02</b>
          <span data-i18n="run_step2">Находим пик</span>
        </span>
        <span className="rstep" data-ph="3">
          <b>03</b>
          <span data-i18n="run_step3">Ставим границы клипа</span>
        </span>
        <span className="rstep" data-ph="4">
          <b>04</b>
          <span data-i18n="run_step4">Отдаём готовый файл</span>
        </span>
      </div>

      <div className="stage__grid">
        {/* ————— исходник ————— */}
        <div className="pane pane--src">
          <div className="pane__head">
            <span className="tag tag--in" data-i18n="tag_source">Исходник</span>
            <span className="pane__meta">
              <span className="src--tw">Twitch VOD · 3:41:20</span>
              <span className="src--kick">Kick VOD · 3:41:20</span>
              <span className="src--yt">YouTube · 3:41:20</span>
            </span>
          </div>

          <div className="frame frame--wide">
            <video
              className="frame__vid"
              id="heroVidWide"
              ref={wideVidRef}
              src={CLIPS[platform]?.src || '/demo/hero-twitch.mp4'}
              poster={CLIPS[platform]?.poster || '/demo/hero-twitch.jpg'}
              muted
              playsInline
              loop
              preload="metadata"
              aria-hidden="true"
              tabIndex="-1"
              onError={() => setNoVideo(true)}
              onLoadedData={() => setNoVideo(false)}
            >
              <source
                src={CLIPS[platform]?.src || '/demo/hero-twitch.mp4'}
                type="video/mp4"
              />
            </video>
            <svg
              className="frame__fb"
              viewBox="0 0 320 180"
              preserveAspectRatio="xMidYMid slice"
              role="img"
              aria-label="Кадр записи: стример за столом, справа лента чата"
              data-i18n-aria="aria_frame"
            >
              <rect width="320" height="180" fill="#101015" />
              <circle cx="118" cy="72" r="62" fill="#3da9fc" opacity=".16" />
              <rect x="18" y="24" width="118" height="66" fill="#16161d" stroke="#2b2b36" />
              <rect x="26" y="70" width="8" height="14" fill="#d8ff3e" />
              <rect x="38" y="60" width="8" height="24" fill="#d8ff3e" opacity=".7" />
              <rect x="50" y="66" width="8" height="18" fill="#d8ff3e" opacity=".5" />
              <rect x="62" y="52" width="8" height="32" fill="#ff4d2e" />
              <rect x="74" y="64" width="8" height="20" fill="#d8ff3e" opacity=".6" />
              <circle cx="150" cy="86" r="30" fill="#f4f1ea" />
              <path d="M120 84a30 30 0 0 1 60 0" fill="none" stroke="#ff4d2e" strokeWidth="6" />
              <rect x="114" y="66" width="10" height="22" rx="5" fill="#ff4d2e" />
              <rect x="176" y="66" width="10" height="22" rx="5" fill="#ff4d2e" />
              <path d="M104 180c0-30 21-50 46-50s46 20 46 50z" fill="#3da9fc" />
              <rect x="196" y="120" width="34" height="8" rx="4" fill="#5f5d58" />
              <rect x="204" y="128" width="18" height="30" fill="#5f5d58" />
              <rect x="244" y="16" width="62" height="148" fill="#0c0c10" stroke="#2b2b36" />
              <rect x="252" y="26" width="46" height="6" rx="3" fill="#5f5d58" />
              <rect x="252" y="38" width="34" height="6" rx="3" fill="#5f5d58" />
              <rect x="252" y="50" width="42" height="6" rx="3" fill="#d8ff3e" />
              <rect x="252" y="62" width="40" height="6" rx="3" fill="#d8ff3e" />
              <rect x="252" y="74" width="46" height="6" rx="3" fill="#d8ff3e" />
              <rect x="252" y="86" width="30" height="6" rx="3" fill="#ff5fc4" />
              <rect x="252" y="98" width="44" height="6" rx="3" fill="#d8ff3e" />
              <rect x="252" y="110" width="36" height="6" rx="3" fill="#5f5d58" />
              <rect x="252" y="122" width="40" height="6" rx="3" fill="#5f5d58" />
            </svg>
          </div>

          {/* дорожка сигнала: 84 столбика */}
          <div className="tl" id="heroTl">
            <div className="tl__bars tl__bars--dim" id="tlDim" aria-hidden="true">
              {bars.map((bar, i) => (
                <span key={`dim-${i}`} style={{ height: bar.height }} />
              ))}
            </div>
            <div className="tl__bars tl__bars--lit" id="tlLit" aria-hidden="true">
              {bars.map((bar, i) => (
                <span
                  key={`lit-${i}`}
                  style={{ height: bar.height }}
                  className={bar.isPeak ? 'is-peak' : ''}
                />
              ))}
            </div>
            <div className="tl__head" aria-hidden="true"></div>
            <div className="tl__win" aria-hidden="true">
              <span className="tl__wintag">01:12:38 → 01:13:19</span>
            </div>
          </div>
          <div className="tl__axis">
            <span>0:00</span>
            <span>1:50:40</span>
            <span>3:41:20</span>
          </div>

          <p className="proof">
            <span className="src--tw" data-i18n="proof_tw">
              Всплеск чата ×4.8 к фону · 213 уникальных зрителей за 10 секунд
            </span>
            <span className="src--kick" data-i18n="proof_kick">
              Всплеск чата Kick ×4.8 к фону · 213 зрителей за 10 секунд
            </span>
            <span className="src--yt" data-i18n="proof_yt">
              Пик перемоток ×2.9 к фону · этот кусок пересматривали чаще всего
            </span>
          </p>
        </div>

        {/* ————— стрелка ————— */}
        <div className="stage__arrow" aria-hidden="true">
          <svg width="34" height="34" viewBox="0 0 34 34" fill="none">
            <path d="M3 17h26" stroke="currentColor" strokeWidth="2.5" />
            <path
              d="M21 8l10 9-10 9"
              stroke="currentColor"
              strokeWidth="2.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          <span data-i18n="stage_arrow">режет и рендерит</span>
        </div>

        {/* ————— результат ————— */}
        <div className="pane out">
          <div className="pane__head">
            <span className="tag tag--out" data-i18n="tag_out">Готовый клип</span>
            <span className="pane__meta">0:41 · 9:16</span>
          </div>

          <div className="frame frame--vert">
            <div className="out__wait">
              <svg width="22" height="22" viewBox="0 0 22 22" fill="none" aria-hidden="true">
                <circle cx="11" cy="11" r="9" stroke="currentColor" strokeWidth="1.6" />
                <path d="M11 6v5l3.5 2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
              </svg>
              <span data-i18n="out_wait">ждём момент</span>
            </div>
            <div className="clipwrap">
              <video
                className="frame__vid"
                id="heroVidVert"
                ref={vertVidRef}
                src={CLIPS[platform]?.src || '/demo/hero-twitch.mp4'}
                poster={CLIPS[platform]?.poster || '/demo/hero-twitch.jpg'}
                muted
                playsInline
                loop
                preload="metadata"
                aria-hidden="true"
                tabIndex="-1"
                onError={() => setNoVideo(true)}
                onLoadedData={() => setNoVideo(false)}
              >
                <source
                  src={CLIPS[platform]?.src || '/demo/hero-twitch.mp4'}
                  type="video/mp4"
                />
              </video>
              <svg
                className="frame__fb"
                viewBox="0 0 320 180"
                preserveAspectRatio="xMidYMid slice"
                aria-hidden="true"
              >
                <rect width="320" height="180" fill="#101015" />
                <circle cx="150" cy="72" r="62" fill="#3da9fc" opacity=".16" />
                <circle cx="150" cy="86" r="30" fill="#f4f1ea" />
                <path d="M120 84a30 30 0 0 1 60 0" fill="none" stroke="#ff4d2e" strokeWidth="6" />
                <rect x="114" y="66" width="10" height="22" rx="5" fill="#ff4d2e" />
                <rect x="176" y="66" width="10" height="22" rx="5" fill="#ff4d2e" />
                <path d="M104 180c0-30 21-50 46-50s46 20 46 50z" fill="#3da9fc" />
              </svg>
              <span className="cap">
                <span className="src--tw" data-i18n="cap_tw">
                  I cannot believe that actually worked
                </span>
                <span className="src--kick" data-i18n="cap_kick">Момент отмечен чатом</span>
                <span className="src--yt" data-i18n="cap_yt">
                  this is the part everyone rewinds
                </span>
              </span>
            </div>
          </div>

          <div className="filecard">
            <div className="filecard__n">
              <span className="src--tw" data-i18n="file_tw">cant-believe-that-worked.mp4</span>
              <span className="src--kick" data-i18n="file_kick">kick-highlight.mp4</span>
              <span className="src--yt" data-i18n="file_yt">the-part-everyone-rewinds.mp4</span>
            </div>
            <div className="filecard__m" data-i18n="file_meta">+ .srt · 1080×1920 · субтитры вшиты</div>
          </div>
        </div>
      </div>
    </div>
  );
}
