import { useEffect, useRef } from 'react';
import './mail-to-clip.css';

/* Письмо, которое становится клипом.

   Картинка к странице подтверждения адреса (VerifyEmailPage). Человек пришёл
   сюда из письма, а ушёл в нарезку — ровно этот переход она и показывает:
   конверт со ссылкой проверяется, получает штамп, открывается, переворачивается
   и оказывается готовым вертикальным клипом с вшитым субтитром «адрес
   подтверждён». Тот же клип, что продукт отдаёт на выходе: кадр 9:16 из
   демо-ролика первого экрана, надпись шрифтом, которым текст вжигается в видео,
   имя файла по словам субтитра.

   Состояний три, и каждое читается без подписи:
     checking — по конверту ходит луч, печать крутится пунктиром;
     done     — печать с галочкой, конверт превращается в клип;
     failed   — конверт вздрагивает, ссылка перечёркнута, сверху наклейка.
   Смысл экрана при этом несёт текст рядом, а не картинка: она целиком скрыта
   от чтения с экрана и ничего не решает. Порядок кадров задан задержками в
   CSS — от конца анимации не зависит ни одна надпись и ни одна кнопка.

   При prefers-reduced-motion каждое состояние сразу стоит в последнем кадре
   (см. mail-to-clip.css), видео не запускается — остаётся постер. */

const CLIP = { src: '/demo/hero-twitch.mp4', poster: '/demo/hero-twitch.jpg' };

// Видео трогается, когда кадр начинает проявляться: раньше его не видно, а
// ролик, начатый заранее, показал бы середину вместо начала.
const PLAY_AFTER_MS = 1450;

function reducedMotion() {
  return typeof window !== 'undefined' && Boolean(window.matchMedia)
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

export default function MailToClip({ state, reason = 'expired', t }) {
  const videoRef = useRef(null);

  useEffect(() => {
    const video = videoRef.current;
    if (state !== 'done' || !video || reducedMotion()) return undefined;
    const timer = setTimeout(() => {
      const playing = video.play();
      // Нет файла или автозапуск запрещён — остаётся постер, это не поломка.
      if (playing && playing.catch) playing.catch(() => {});
    }, PLAY_AFTER_MS);
    return () => { clearTimeout(timer); video.pause(); };
  }, [state]);

  // Субтитр — те же два слова, что и заголовок страницы: клип «говорит» то,
  // что только что случилось.
  const words = [t('auth_verify_done_a', 'Адрес'), t('auth_verify_done_b', 'подтверждён')];

  return (
    <div className="m2c" data-state={state} data-reason={reason} aria-hidden="true">
      <div className="m2c__glow" />

      {/* ————— конверт ————— */}
      <div className="m2c__mail">
        <div className="m2c__body">
          <span className="m2c__link">
            <b>peakclip</b>/verify?token=<i>••••••</i>
          </span>
          {/* Марка — знак Peakclip: четыре столбика сигнала из шапки. */}
          <span className="m2c__stamp">
            <svg width="20" height="20" viewBox="0 0 26 26">
              <rect x="0" y="14" width="5" height="12" fill="#3da9fc" />
              <rect x="7" y="8" width="5" height="18" fill="#d8ff3e" />
              <rect x="14" y="0" width="5" height="26" fill="#ff4d2e" />
              <rect x="21" y="11" width="5" height="15" fill="#ff5fc4" />
            </svg>
          </span>
          <span className="m2c__scan" />
        </div>

        <div className="m2c__flap">
          <svg viewBox="0 0 100 56" preserveAspectRatio="none">
            <path d="M0.5 0.5 L50 54.5 L99.5 0.5 Z" vectorEffect="non-scaling-stroke" />
          </svg>
        </div>

        {/* Печать на острие клапана. Круг от руки — тот же, что обводит
            выбранное в формах сайта (--circle-on в index.css). */}
        <svg className="m2c__seal" viewBox="0 0 44 44">
          <circle className="m2c__disc" cx="22" cy="22" r="19" />
          <circle className="m2c__ring" cx="22" cy="22" r="17" />
          <path className="m2c__ring-ok"
                d="M22 3.5c10.5.3 18.4 8.4 18.5 18.6C40.4 32.6 32.3 40.6 22 40.5 11.6 40.4 3.6 32.2 3.5 22 3.4 11.4 11.7 3.4 22 3.5" />
          <path className="m2c__tick" pathLength="1" d="M14.2 22.6l5.4 5.5 10.8-11.4" />
          <path className="m2c__cross" pathLength="1" d="M16.5 16.5l11 11M27.5 16.5l-11 11" />
        </svg>

        <span className="m2c__sticker">
          {reason === 'offline'
            ? t('auth_verify_stamp_offline', 'Нет ответа')
            : t('auth_verify_stamp_expired', 'Устарела')}
        </span>
      </div>

      {/* ————— готовый клип ————— */}
      <div className="m2c__out">
        <div className="m2c__head">
          <span className="tag tag--out">{t('tag_out', 'Готовый клип')}</span>
          <span className="m2c__meta">0:11 · 9:16</span>
        </div>

        <div className="m2c__frame">
          <div className="m2c__render">
            <video
              ref={videoRef}
              className="m2c__video"
              poster={CLIP.poster}
              muted
              playsInline
              loop
              preload="none"
              tabIndex={-1}
            >
              <source src={CLIP.src} type="video/mp4" />
            </video>
            <span className="m2c__cap">
              {words.map((word, index) => (
                <span key={index} style={{ '--i': index }}>{word}</span>
              ))}
            </span>
            <span className="m2c__bar" />
          </div>
        </div>

        <div className="m2c__file">
          <div className="m2c__name">{t('auth_verify_file', 'adres-podtverzhden.mp4')}</div>
          <div className="m2c__fmeta">{t('file_meta', '+ .srt · 1080×1920 · субтитры вшиты')}</div>
        </div>
      </div>
    </div>
  );
}
