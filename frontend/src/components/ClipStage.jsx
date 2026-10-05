
/* Окно правки клипа. Одно на два места: главная (RunTool — сразу после
   нарезки) и вкладка истории в профиле (ClipHistoryTab). Разметка здесь, а
   всё поведение — в legacy.js: карточки собирает clipCard, обработчики
   делегированы на document и ищут .clip, поэтому окну всё равно, на какой
   странице оно стоит.

   Нативный <dialog>: ловушка фокуса, Esc, inert для фона и возврат фокуса на
   то, откуда открыли, — всё это браузер делает сам. В окне входа тот же
   минимум пришлось писать руками (components/auth/AuthModal.jsx), и
   повторять это второй раз незачем. */
export default function ClipStage() {
  return (
    <dialog className="clipstage" id="clipStage">
      <div className="clipstage__bar">
        {/* Место клипа названо в паспорте карточки. Здесь только положение в
             прогоне: «2 из 10» отвечает на другой вопрос, сколько ещё осталось
             посмотреть. В полосе нет ничего, кроме навигации: «Вшить во все»
             стоит в подвале карточки, рядом с «Вшить в MP4», — оба действия
             пишут файл и должны стоять рядом. */}
        <span className="clipstage__count" id="clipStageCount" aria-live="polite"></span>
        <div className="clipstage__nav">
          {/* Удалить открытый клип. Скрыта, пока удалять нельзя: идёт нарезка,
               слепое сравнение, локальный инструмент или окно открыто из
               истории (legacy.js: syncManage). Стоит через зазор от стрелок —
               промахнуться мимо «дальше» и удалить клип нельзя. */}
          {/* Заменить открытый клип другим моментом. Скрыта там же, где
               «Удалить», и ещё в «подряд» и в режиме двух топов. */}
          <button type="button" className="clipstage__replace" id="clipStageReplace" hidden
                  data-i18n-aria="js_clip_replace" aria-label="Заменить клип">
            <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
              <path d="M4 7.5h10.5M12 4.5l3 3-3 3M16 12.5H5.5M8 9.5l-3 3 3 3"
                    fill="none" stroke="currentColor" strokeWidth="1.8"
                    strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>
          <button type="button" className="clipstage__delete" id="clipStageDelete" hidden
                  data-i18n-aria="js_clip_delete" aria-label="Удалить клип">
            <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
              <path d="M3.5 5.5h13M8 5.5V3.8h4v1.7M5.2 5.5l.9 11h7.8l.9-11M8.4 8.5v5.5M11.6 8.5v5.5"
                    fill="none" stroke="currentColor" strokeWidth="1.8"
                    strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>
          <button type="button" className="clipstage__step" id="clipStagePrev"
                  data-i18n-aria="js_stage_prev" aria-label="Предыдущий клип (←)">
            <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
              <path d="M12.5 3.5L6 10l6.5 6.5" fill="none" stroke="currentColor"
                    strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>
          <button type="button" className="clipstage__step" id="clipStageNext"
                  data-i18n-aria="js_stage_next" aria-label="Следующий клип (→)">
            <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
              <path d="M7.5 3.5L14 10l-6.5 6.5" fill="none" stroke="currentColor"
                    strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>
          <button type="button" className="clipstage__close" id="clipStageClose"
                  data-i18n-aria="js_stage_close" aria-label="Закрыть (Esc)">
            <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
              <path d="M4.5 4.5l11 11M15.5 4.5l-11 11" fill="none" stroke="currentColor"
                    strokeWidth="2.2" strokeLinecap="round"/>
            </svg>
          </button>
        </div>
      </div>
      <div className="clips" id="clipsList"></div>
    </dialog>
  );
}
