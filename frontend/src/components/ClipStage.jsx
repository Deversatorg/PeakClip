
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { useI18n } from '../useI18n';
import { EMPTY_STAGE_MANAGE } from '../features/clip-editor/stageManageStore';

/** @type {import('../features/clip-editor/editorProvider').StageCommands} */
const NOOP_COMMANDS = { open(_key) {}, close() {}, step(_delta) {}, release() {} };
/** @type {Pick<import('../features/clip-editor/editorProvider').ManageCommands, 'removeOpen' | 'replaceOpen'>} */
const NOOP_MANAGE = { removeOpen() {}, replaceOpen() {} };

/* Окно правки клипа. Одно на два места: главная (RunForm — сразу после
   нарезки) и вкладка истории в профиле (ClipHistoryTab). React выводит счётчик
   и доступность листания из editorSession; карточки и остальные действия пока
   остаются в legacy.js. Поэтому окну всё равно, на какой странице оно стоит.

   Нативный <dialog>: ловушка фокуса, Esc, inert для фона и возврат фокуса на
   то, откуда открыли, — всё это браузер делает сам. В окне входа тот же
   минимум пришлось писать руками (components/auth/AuthModal.jsx), и
   повторять это второй раз незачем. */
export default function ClipStage({ session, commands = NOOP_COMMANDS, manage = NOOP_MANAGE,
                                    controls = EMPTY_STAGE_MANAGE }) {
  const { t } = useI18n();
  const dialogRef = useRef(null);
  useEffect(() => {
    const dialog = dialogRef.current;
    return () => {
      // Route changes can remove an open dialog without a native close event.
      if (dialog?.open || session.getSnapshot().selectedKey !== null) commands.release();
    };
  }, [commands, session]);
  const { clipKeys, selectedKey } = useSyncExternalStore(
    session.subscribe, session.getSnapshot, session.getSnapshot);
  const { removeVisible, replaceVisible, busy } = useSyncExternalStore(
    controls.subscribe, controls.getSnapshot, controls.getSnapshot);
  const index = selectedKey === null ? -1 : clipKeys.indexOf(selectedKey);
  const count = index < 0 ? '' : t('js_stage_count', '{i} из {n}')
    .replace('{i}', String(index + 1)).replace('{n}', String(clipKeys.length));
  const single = clipKeys.length < 2;
  const handleBackdropClick = (event) => {
    const dialog = event.currentTarget;
    if (!dialog.open || event.target !== dialog) return;
    const box = dialog.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right ||
        event.clientY < box.top || event.clientY > box.bottom) commands.close();
  };
  const handleKeyDown = (event) => {
    if (!event.currentTarget.open || (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight')) return;
    if (!event.target?.closest || event.target.closest(
      'input, textarea, select, video, .clip__tab, [role="slider"], [contenteditable=""], [contenteditable=true]')) return;
    event.preventDefault();
    commands.step(event.key === 'ArrowLeft' ? -1 : 1);
  };
  return (
    <dialog ref={dialogRef} className="clipstage" id="clipStage" onClick={handleBackdropClick}
            onKeyDown={handleKeyDown} onClose={(event) => {
              // Событие close приходит задачей позже закрытия. Если окно за это
              // время открыли снова (другой клип), уборка прежнего не должна его
              // закрыть: карточку и плеер уже сменил openStage.
              if (!event.currentTarget.open) commands.release();
            }}>
      <div className="clipstage__bar">
        {/* Место клипа названо в паспорте карточки. Здесь только положение в
             прогоне: «2 из 10» отвечает на другой вопрос, сколько ещё осталось
             посмотреть. В полосе нет ничего, кроме навигации: «Вшить во все»
             стоит в подвале карточки, рядом с «Вшить в MP4», — оба действия
             пишут файл и должны стоять рядом. */}
        <span className="clipstage__count" id="clipStageCount" aria-live="polite">{count}</span>
        <div className="clipstage__nav">
          {/* Удалить открытый клип. Скрыта, пока удалять нельзя: идёт нарезка,
               слепое сравнение, локальный инструмент или окно открыто из
               истории (stageManageStore). Стоит через зазор от стрелок —
               промахнуться мимо «дальше» и удалить клип нельзя. */}
          {/* Заменить открытый клип другим моментом. Скрыта там же, где
               «Удалить», и ещё в «подряд» и в режиме двух топов. */}
          <button type="button" className="clipstage__replace" id="clipStageReplace"
                  hidden={!replaceVisible} disabled={busy}
                  onClick={() => manage.replaceOpen()}
                  data-i18n-aria="js_clip_replace" aria-label="Заменить клип">
            <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
              <path d="M4 7.5h10.5M12 4.5l3 3-3 3M16 12.5H5.5M8 9.5l-3 3 3 3"
                    fill="none" stroke="currentColor" strokeWidth="1.8"
                    strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>
          <button type="button" className="clipstage__delete" id="clipStageDelete"
                  hidden={!removeVisible} disabled={busy}
                  onClick={() => manage.removeOpen()}
                  data-i18n-aria="js_clip_delete" aria-label="Удалить клип">
            <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
              <path d="M3.5 5.5h13M8 5.5V3.8h4v1.7M5.2 5.5l.9 11h7.8l.9-11M8.4 8.5v5.5M11.6 8.5v5.5"
                    fill="none" stroke="currentColor" strokeWidth="1.8"
                    strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>
          <button type="button" className="clipstage__step" id="clipStagePrev" disabled={single}
                  onClick={() => commands.step(-1)}
                  data-i18n-aria="js_stage_prev" aria-label="Предыдущий клип (←)">
            <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
              <path d="M12.5 3.5L6 10l6.5 6.5" fill="none" stroke="currentColor"
                    strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>
          <button type="button" className="clipstage__step" id="clipStageNext" disabled={single}
                  onClick={() => commands.step(1)}
                  data-i18n-aria="js_stage_next" aria-label="Следующий клип (→)">
            <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
              <path d="M7.5 3.5L14 10l-6.5 6.5" fill="none" stroke="currentColor"
                    strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>
          <button type="button" className="clipstage__close" id="clipStageClose"
                  onClick={() => commands.close()}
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
