
export default function How() {
  return (
    <>
<section className="section" id="how" aria-labelledby="how-title">
  <div className="shell">
    <div className="section__head reveal">
      <div className="section__num">01</div>
      <div>
        <span className="eyebrow">How it works</span>
        <h2 className="section__title" id="how-title" data-i18n="how_title">Ссылка на входе, папка с клипами на выходе</h2>
      </div>
    </div>

    <div className="steps-grid reveal">
      <article className="step">
        <div className="step__k">01</div>
        <svg className="step__icon" width="44" height="44" viewBox="0 0 44 44" aria-hidden="true" fill="none">
          <rect x="2" y="14" width="22" height="16" rx="8" stroke="#f4f1ea" strokeWidth="2.5"/>
          <rect x="20" y="14" width="22" height="16" rx="8" stroke="#d8ff3e" strokeWidth="2.5"/>
          <line x1="15" y1="22" x2="29" y2="22" stroke="#ff4d2e" strokeWidth="2.5"/>
        </svg>
        <h3 data-i18n="how_step1_h">Вставляете ссылку</h3>
        <p data-i18n="how_step1_p">twitch.tv/videos/… или youtube.com/watch?v=… — источник определяется по адресу. Дальше пара параметров: сколько клипов и какой максимум длины.</p>
      </article>

      <article className="step">
        <div className="step__k">02</div>
        {/* Иконка меняется вместе с источником: волны от реплики — это чат,
             стопка догоняющих треугольников — перемотки. Разные механики не
             должны прятаться за одним универсальным значком. */}
        <svg className="step__icon src--tw" width="44" height="44" viewBox="0 0 44 44" aria-hidden="true" fill="none">
          <circle cx="8" cy="34" r="4" fill="#d8ff3e"/>
          <path d="M8 24a10 10 0 0 1 10 10" stroke="#f4f1ea" strokeWidth="2.5"/>
          <path d="M8 15a19 19 0 0 1 19 19" stroke="#f4f1ea" strokeWidth="2.5"/>
          <path d="M8 6a28 28 0 0 1 28 28" stroke="#ff4d2e" strokeWidth="2.5"/>
        </svg>
        <svg className="step__icon src--yt" width="44" height="44" viewBox="0 0 44 44" aria-hidden="true" fill="none">
          <path d="M4 6l13 9-13 9z" fill="#f4f1ea" opacity=".3"/>
          <path d="M15 6l13 9-13 9z" fill="#f4f1ea" opacity=".6"/>
          <path d="M26 6l13 9-13 9z" fill="#ff4d2e"/>
          <line x1="2" y1="34" x2="42" y2="34" stroke="#f4f1ea" strokeWidth="2.5"/>
          <rect x="24" y="29" width="11" height="10" fill="#d8ff3e"/>
        </svg>
        <h3 data-i18n="how_step2_h">Снимает сигнал зрителей</h3>
        <p className="src--tw" data-i18n="how_step2_p_tw">Чат сэмплируется по всей длине VOD параллельно, а не подряд с начала — покрытие доходит до 100%.</p>
        <p className="src--yt" data-i18n="how_step2_p_yt">График most replayed читается целиком. Нет графика — идут главы видео, нет и глав — равномерная раскладка по таймлайну.</p>
      </article>

      <article className="step">
        <div className="step__k">03</div>
        <svg className="step__icon" width="44" height="44" viewBox="0 0 44 44" aria-hidden="true" fill="none">
          <polyline points="2,34 10,30 16,32 22,10 28,26 34,22 42,28" stroke="#f4f1ea" strokeWidth="2.5"
                    strokeLinejoin="round" strokeLinecap="round"/>
          <circle cx="22" cy="10" r="6" fill="#ff4d2e"/>
          <line x1="2" y1="40" x2="42" y2="40" stroke="#d8ff3e" strokeWidth="2.5"/>
        </svg>
        <h3 data-i18n="how_step3_h">Считает всплески</h3>
        <p className="src--tw" data-i18n="how_step3_p_tw">Уникальные зрители важнее спамера-одиночки, реакции весят ×4, задержка чата сдвигается назад.</p>
        <p className="src--yt" data-i18n="how_step3_p_yt">Пики перемоток нормируются к фону самого видео: остаётся то, что реально выше обычного, а не просто выше соседей.</p>
      </article>

      <article className="step">
        <div className="step__k">04</div>
        <svg className="step__icon" width="44" height="44" viewBox="0 0 44 44" aria-hidden="true" fill="none">
          <rect x="2" y="8" width="40" height="28" stroke="#f4f1ea" strokeWidth="2.5"/>
          <rect x="6" y="12" width="6" height="6" fill="#3da9fc"/>
          <rect x="6" y="26" width="6" height="6" fill="#3da9fc"/>
          <rect x="32" y="12" width="6" height="6" fill="#3da9fc"/>
          <rect x="32" y="26" width="6" height="6" fill="#3da9fc"/>
          <line x1="22" y1="2" x2="22" y2="42" stroke="#d8ff3e" strokeWidth="2.5" strokeDasharray="5 4"/>
        </svg>
        <h3 data-i18n="how_step4_h">Режет по фразам</h3>
        <p className="src--tw" data-i18n="how_step4_p_tw">Границы снимаются с пауз и границ фраз распознанной речи, а перекодирование покадровое — клип не начинается с середины слова.</p>
        <p className="src--yt" data-i18n="how_step4_p_yt">Если у видео есть субтитры, границы берутся прямо из них — распознавать речь заново не нужно. Перекодирование всё так же покадровое.</p>
      </article>
    </div>

    <div className="facts">
      <article className="factcard reveal">
        <div className="factcard__bar"></div>
        <h3 data-i18n="how_fact1_h">Не пересказ, а реакция</h3>
        <p data-i18n="how_fact1_p">Момент выбирает не языковая модель по транскрипту, а измеримый след зрителей: всплеск в чате на Twitch, пик перемоток на YouTube. К каждому клипу прилагается график — видно, на чём он взлетел.</p>
      </article>
      <article className="factcard reveal">
        <div className="factcard__bar"></div>
        <h3 data-i18n="how_fact2_h">Два источника — два измерителя</h3>
        <p data-i18n="how_fact2_p">Twitch отдаёт чат кусками по ~59 сообщений, поэтому Peakclip сэмплирует всю длину VOD и уточняет лучшие участки с шагом 5 секунд. У YouTube чата нет — там читается график most replayed, с откатом на главы. Общего «универсального ИИ-детектора» нет: под каждый источник свой измеритель.</p>
      </article>
      <article className="factcard reveal">
        <div className="factcard__bar"></div>
        <h3 data-i18n="how_fact3_h">Всё считается локально</h3>
        <p data-i18n="how_fact3_p">Скан, распознавание речи и рендер идут на вашей машине — в браузере, в Docker или из командной строки. Ни видео, ни чат, ни ссылка никуда не выгружаются.</p>
      </article>
    </div>
  </div>
</section>
    </>
  );
}
