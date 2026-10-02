
export default function Shorts() {
  return (
    <>
<section className="section section--line" id="shorts" aria-labelledby="shorts-title">
  <div className="shell">
    <div className="section__head reveal">
      <div className="section__num">02</div>
      <div>
        <span className="eyebrow eyebrow--out">Video out</span>
        <h2 className="section__title" id="shorts-title" data-i18n="shorts_title">Генерация видео: на выходе файлы, а не таймкоды</h2>
      </div>
    </div>

    <div className="shorts__grid">
      <div className="reveal">
        <p className="lede" data-i18n="shorts_desc">Большинство «анализаторов» отдают список секунд и оставляют вас наедине с монтажкой. Peakclip доводит момент до готового ролика — одинаково для стрима с Twitch и для видео с YouTube: качает только нужный отрезок, режет его покадрово и сам решает, где клип начинается и заканчивается. Речь распознаётся тут же, локально — так появляются субтитры и название файла.</p>

        <ul className="outlist">
          <li>
            <span className="outlist__dot" aria-hidden="true"></span>
            <div>
              <b data-i18n="shorts_li1_b">Готовый видеофайл</b>
              <p data-i18n="shorts_li1_p">Отрезок скачивается через yt-dlp и перекодируется покадрово — начало не съезжает к ближайшему ключевому кадру. Клип сразу играется прямо на этой странице.</p>
            </div>
          </li>
          <li>
            <span className="outlist__dot" aria-hidden="true"></span>
            <div>
              <b data-i18n="shorts_li2_b">Субтитры: файлом или в кадре</b>
              <p data-i18n="shorts_li2_p">Рядом с клипом ложится .srt с таймингами от нуля ролика. Галочка «вшить субтитры» запекает их в картинку — чтобы видео читалось без звука в ленте TikTok, Shorts и Reels.</p>
            </div>
          </li>
          <li>
            <span className="outlist__dot" aria-hidden="true"></span>
            <div>
              <b data-i18n="shorts_li3_b">Название из самой реплики</b>
              <p data-i18n="shorts_li3_p">Файл называется фразой-панчлайном из клипа, а clips.csv собирает длительность и то, как выбраны границы — удобно выкладывать пачкой.</p>
            </div>
          </li>
        </ul>

        <p className="outnote">
          <span className="sticker sticker--live" data-i18n="shorts_vert_sticker">Вертикальный кадр 9:16</span>
          <span data-i18n="shorts_vert_desc">Три способа поставить клип вертикально: размытые поля, обрезка по центру
          и умный кадр, который едет за лицом и действием. Умному нужны opencv и модель YuNet; если их нет в сборке,
          форма скажет об этом до запуска.</span>
        </p>
      </div>

      {/* flat illustration: burned-in subtitles + cut on pauses */}
      <svg className="shorts__art reveal" viewBox="0 0 520 400" role="img"
           aria-label="Иллюстрация: кадр клипа с вшитыми субтитрами и дорожка звука, разрезанная по паузам" data-i18n-aria="aria_ill_2">
        <defs>
          <clipPath id="artFrame"><rect x="16" y="20" width="400" height="225"/></clipPath>
          <filter id="artSoft" x="-25%" y="-25%" width="150%" height="150%">
            <feGaussianBlur stdDeviation="7"/>
          </filter>
        </defs>

        <rect x="16" y="20" width="400" height="225" fill="#101015" stroke="#2b2b36" strokeWidth="2"/>

        <g clipPath="url(#artFrame)">
          <circle className="an art-lamp" cx="360" cy="66" r="26" fill="#d8ff3e"/>
          <rect x="52" y="70" width="34" height="34" fill="#ff4d2e" transform="rotate(-14 69 87)"/>

          <g className="an art-figure">
            <rect x="120" y="140" width="176" height="105" rx="26" fill="#3da9fc"/>
            <circle cx="208" cy="116" r="34" fill="#f4f1ea"/>
          </g>

          <rect className="an art-cap art-cap--a" x="96" y="188" width="240" height="18" fill="#f4f1ea"/>
          <rect className="an art-cap art-cap--b" x="136" y="212" width="160" height="18" fill="#ff5fc4"/>

          {/* Затемнение и рамка едут вместе: это одно решение "что оставить",
               а не два независимых украшения. Лежит поверх всей сцены, включая
               подписи, — то, что выпадает из кадра, гаснет целиком. */}
          <g className="an art-crop">
            <rect className="art-blur" x="-20" y="20" width="173" height="225" fill="#08080a"
                  filter="url(#artSoft)"/>
            <rect className="art-blur" x="279" y="20" width="173" height="225" fill="#08080a"
                  filter="url(#artSoft)"/>
            <rect className="an art-cropline" x="153" y="20" width="126" height="225" fill="none"
                  stroke="#d8ff3e" strokeWidth="2" strokeDasharray="9 7"/>
          </g>
        </g>
        <rect x="432" y="20" width="72" height="72" fill="none" stroke="#ff5fc4" strokeWidth="2"/>
        <text x="468" y="52" textAnchor="middle" fill="#f4f1ea"
              fontFamily="'JetBrains Mono',monospace" fontSize="15">.ass</text>
        <text x="468" y="72" textAnchor="middle" fill="#5f5d58"
              fontFamily="'JetBrains Mono',monospace" fontSize="11">00:00</text>

        <text x="216" y="268" textAnchor="middle" fill="#d8ff3e"
              fontFamily="'JetBrains Mono',monospace" fontSize="12" data-i18n="svg_ready">9:16 · ГОТОВО</text>

        <rect x="16" y="288" width="488" height="88" fill="#16161d" stroke="#2b2b36" strokeWidth="1"/>
        <rect x="175" y="288" width="208" height="88" fill="#d8ff3e" opacity=".07"/>
        <g className="wf">
          <rect x="32" y="327" width="5" height="10" rx="2.5" className="wf-dim"/>
          <rect x="45" y="312" width="5" height="40" rx="2.5" className="wf-dim"/>
          <rect x="58" y="323" width="5" height="18" rx="2.5" className="wf-dim"/>
          <rect x="71" y="313" width="5" height="38" rx="2.5" className="wf-dim"/>
          <rect x="84" y="320" width="5" height="25" rx="2.5" className="wf-dim"/>
          <rect x="97" y="315" width="5" height="34" rx="2.5" className="wf-dim"/>
          <rect x="110" y="316" width="5" height="31" rx="2.5" className="wf-dim"/>
          <rect x="123" y="318" width="5" height="29" rx="2.5" className="wf-dim"/>
          <rect x="136" y="314" width="5" height="36" rx="2.5" className="wf-dim"/>
          <rect x="149" y="321" width="5" height="22" rx="2.5" className="wf-dim"/>
          <rect x="162" y="329" width="5" height="6" rx="2.5" className="wf-dim"/>
          <rect x="175" y="329" width="5" height="6" rx="2.5" className="wf-dim"/>
          <rect x="188" y="329" width="5" height="6" rx="2.5" className="wf-dim"/>
          <rect x="201" y="318" width="5" height="27" rx="2.5" className="wf-acid"/>
          <rect x="214" y="306" width="5" height="53" rx="2.5" className="wf-acid"/>
          <rect x="227" y="314" width="5" height="35" rx="2.5" className="wf-acid"/>
          <rect x="240" y="307" width="5" height="50" rx="2.5" className="wf-acid"/>
          <rect x="253" y="311" width="5" height="42" rx="2.5" className="wf-acid"/>
          <rect x="266" y="309" width="5" height="46" rx="2.5" className="wf-acid"/>
          <rect x="279" y="308" width="5" height="47" rx="2.5" className="wf-acid"/>
          <rect x="292" y="312" width="5" height="40" rx="2.5" className="wf-acid"/>
          <rect x="305" y="306" width="5" height="51" rx="2.5" className="wf-acid"/>
          <rect x="318" y="316" width="5" height="33" rx="2.5" className="wf-acid"/>
          <rect x="331" y="305" width="5" height="54" rx="2.5" className="wf-acid"/>
          <rect x="344" y="320" width="5" height="25" rx="2.5" className="wf-acid"/>
          <rect x="357" y="305" width="5" height="54" rx="2.5" className="wf-acid"/>
          <rect x="370" y="329" width="5" height="6" rx="2.5" className="wf-dim"/>
          <rect x="383" y="329" width="5" height="6" rx="2.5" className="wf-dim"/>
          <rect x="396" y="329" width="5" height="6" rx="2.5" className="wf-dim"/>
          <rect x="409" y="314" width="5" height="35" rx="2.5" className="wf-dim"/>
          <rect x="422" y="317" width="5" height="30" rx="2.5" className="wf-dim"/>
          <rect x="435" y="318" width="5" height="29" rx="2.5" className="wf-dim"/>
          <rect x="448" y="314" width="5" height="35" rx="2.5" className="wf-dim"/>
          <rect x="461" y="320" width="5" height="23" rx="2.5" className="wf-dim"/>
          <rect x="474" y="313" width="5" height="38" rx="2.5" className="wf-dim"/>
          <rect x="487" y="324" width="5" height="16" rx="2.5" className="wf-dim"/>
        </g>
        <line x1="177" y1="288" x2="177" y2="376" stroke="#ff4d2e" strokeWidth="3"/>
        <line x1="385" y1="288" x2="385" y2="376" stroke="#ff4d2e" strokeWidth="3"/>
        <text x="177" y="394" textAnchor="middle" fill="#ff4d2e"
              fontFamily="'JetBrains Mono',monospace" fontSize="11" data-i18n="svg_pause">пауза</text>
        <text x="385" y="394" textAnchor="middle" fill="#ff4d2e"
              fontFamily="'JetBrains Mono',monospace" fontSize="11" data-i18n="svg_pause">пауза</text>
      </svg>
    </div>
  </div>
</section>
    </>
  );
}
