import { useState, useEffect, useRef } from 'react';

const PER_COL = 6;

export default function HeroDeco() {
  const decoRef = useRef(null);
  const [cols, setCols] = useState(6);
  const [picks, setPicks] = useState(['1-2', '4-4']);
  const picksRef = useRef(picks);
  picksRef.current = picks;

  // Measure columns on mount and resize
  useEffect(() => {
    function updateCols() {
      if (!decoRef.current) return;
      const tpl = window.getComputedStyle(decoRef.current).gridTemplateColumns;
      if (tpl && tpl !== 'none') {
        const measured = tpl.split(/\s+/).length;
        if (measured > 0) {
          setCols(Math.max(3, measured));
        }
      }
    }

    updateCols();

    let resizeTimer = null;
    const onResize = () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(updateCols, 200);
    };

    window.addEventListener('resize', onResize);
    return () => {
      clearTimeout(resizeTimer);
      window.removeEventListener('resize', onResize);
    };
  }, []);

  // Animate picking cards
  useEffect(() => {
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduced) return;

    let timer = null;

    function pickNext() {
      const currentCols = cols;
      const allCards = [];
      for (let c = 0; c < currentCols; c++) {
        for (let i = 0; i < PER_COL; i++) {
          allCards.push(`${c}-${i}`);
        }
      }
      if (!allCards.length) return;

      const currentPicks = picksRef.current;
      const available = allCards.filter(id => !currentPicks.includes(id));
      if (!available.length) return;

      const nextPick = available[Math.floor(Math.random() * available.length)];
      // Keep at most 2 active picks: drop the oldest, add the new
      const nextList = currentPicks.length >= 2
        ? [currentPicks[currentPicks.length - 1], nextPick]
        : [...currentPicks, nextPick];

      setPicks(nextList);
    }

    function start() {
      if (timer) return;
      timer = setInterval(pickNext, 2600);
    }

    function stop() {
      clearInterval(timer);
      timer = null;
    }

    // Observe visibility so it doesn't run when offscreen
    let observer = null;
    if (decoRef.current && 'IntersectionObserver' in window) {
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
        { threshold: 0.1 }
      );
      observer.observe(decoRef.current);
    } else {
      start();
    }

    return () => {
      stop();
      if (observer) observer.disconnect();
    };
  }, [cols]);

  return (
    <div className="hero__deco" id="heroDeco" aria-hidden="true" ref={decoRef}>
      {Array.from({ length: cols }, (_, c) => {
        // Base cards for this column
        const baseCards = Array.from({ length: PER_COL }, (_, i) => {
          const id = `${c}-${i}`;
          const hasDot = (c + i) % 3 === 0;
          const w = `${30 + ((c * 7 + i * 13) % 40)}%`;
          const isPick = picks.includes(id);
          return { id, hasDot, w, isPick };
        });

        return (
          <div className="deco__col" key={c}>
            <div className="deco__track">
              {/* First half: real cards */}
              {baseCards.map((card) => (
                <div
                  key={`first-${card.id}`}
                  className={`deco__card${card.hasDot ? ' deco__card--dot' : ''}${card.isPick ? ' is-pick' : ''}`}
                  style={{ '--w': card.w }}
                >
                  <span className="deco__tag">✓</span>
                </div>
              ))}
              {/* Second half: duplicated cards for seamless -50% infinite drift */}
              {baseCards.map((card) => (
                <div
                  key={`dup-${card.id}`}
                  className={`deco__card${card.hasDot ? ' deco__card--dot' : ''}${card.isPick ? ' is-pick' : ''}`}
                  style={{ '--w': card.w }}
                >
                  <span className="deco__tag">✓</span>
                </div>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}
