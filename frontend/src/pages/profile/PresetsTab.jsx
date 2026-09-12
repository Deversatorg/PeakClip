import { useState } from 'react';
import { Link } from 'react-router-dom';
import { duration, methodLabel, verticalLabel } from './format';

/* Пресеты нарезки.

   Зачем вкладка. В форме запуска около пятнадцати параметров, и один автор
   гоняет один и тот же набор на каждый эфир, выставляя его заново вручную.

   Про честность действий. Подставить пресет в форму сейчас нельзя: формой
   владеет legacy.js, а сервера аккаунтов нет. Поэтому кнопки делают только то,
   что действительно делают — меняют основной пресет, переименовывают и удаляют,
   — а про подстановку сказано прямым текстом сверху, а не обещано кнопкой
   «Применить», которая ничего не применяет. */

const SUBTITLE_LABEL = {
  tiktok_classic: 'крупные',
  minimal_pop: 'сдержанные',
  neon_drop: 'неон',
};

function rows(params, t) {
  return [
    [t('preset_top', 'клипов'), params.top],
    [t('preset_pool', 'пул кандидатов'), params.candidate_count],
    [t('preset_len', 'длина'), duration(params.max_duration)],
    [t('preset_method', 'метод'), methodLabel(params.reranker)],
    [t('preset_vertical', 'формат'), verticalLabel(params.vertical)],
    [t('preset_subs', 'субтитры'), SUBTITLE_LABEL[params.subtitle_style] || params.subtitle_style],
    [t('preset_res', 'качество'), params.resolution],
    [t('preset_audio', 'звук'), params.audio_filter],
    [t('preset_skip', 'пропуск начала'), duration(params.ignore_start)],
  ];
}

export default function PresetsTab({ presets: initial, t }) {
  const [presets, setPresets] = useState(initial);
  const [editing, setEditing] = useState(null);
  const [draft, setDraft] = useState('');

  function makeDefault(id) {
    setPresets((all) => all.map((preset) => ({ ...preset, isDefault: preset.id === id })));
  }

  function remove(id) {
    setPresets((all) => all.filter((preset) => preset.id !== id));
  }

  function startRename(preset) {
    setEditing(preset.id);
    setDraft(preset.name);
  }

  function commitRename(id) {
    const name = draft.trim();
    if (name) setPresets((all) => all.map((p) => (p.id === id ? { ...p, name } : p)));
    setEditing(null);
  }

  if (!presets.length) {
    return (
      <div className="prof__empty gcard sketchy">
        <h3>{t('prof_preset_empty_title', 'Пресетов пока нет')}</h3>
        <p>
          {t('prof_preset_empty_text',
            'Набор настроек запуска можно сохранить, чтобы не выставлять пятнадцать параметров заново на каждый эфир.')}
        </p>
        <Link className="btn" to="/#run">{t('prof_preset_empty_cta', 'Собрать первый набор')}</Link>
      </div>
    );
  }

  return (
    <>
      <p className="prof__note">
        {t('prof_preset_note',
          'Пресеты пока не подставляются в форму запуска: это появится вместе с сервером аккаунтов. Сейчас здесь видно, какие наборы сохранены и какой из них основной.')}
      </p>

      <div className="presets">
        {presets.map((preset) => (
          <article className={'preset gcard sketchy' + (preset.isDefault ? ' is-default' : '')}
                   key={preset.id}>
            <header className="preset__head">
              {editing === preset.id ? (
                <input
                  className="preset__rename"
                  value={draft}
                  autoFocus
                  onChange={(event) => setDraft(event.target.value)}
                  onBlur={() => commitRename(preset.id)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') commitRename(preset.id);
                    if (event.key === 'Escape') setEditing(null);
                  }}
                  aria-label={t('prof_preset_rename', 'Новое название')}
                />
              ) : (
                <h3 className="preset__name">{preset.name}</h3>
              )}
              {preset.isDefault ? (
                <span className="preset__badge">{t('prof_preset_default', 'основной')}</span>
              ) : null}
            </header>

            <dl className="preset__rows">
              {rows(preset.params, t).map(([label, value]) => (
                <div className="preset__row" key={label}>
                  <dt>{label}</dt>
                  <dd>{String(value)}</dd>
                </div>
              ))}
            </dl>

            <p className="preset__used">
              {t('prof_preset_used', 'запусков с этим набором')}: {preset.usedCount}
            </p>

            <div className="preset__acts">
              {!preset.isDefault ? (
                <button type="button" className="prof__chip" onClick={() => makeDefault(preset.id)}>
                  {t('prof_preset_make_default', 'Сделать основным')}
                </button>
              ) : null}
              <button type="button" className="prof__chip" onClick={() => startRename(preset)}>
                {t('prof_preset_rename_btn', 'Переименовать')}
              </button>
              <button type="button" className="prof__chip prof__chip--danger"
                      onClick={() => remove(preset.id)}>
                {t('prof_preset_delete', 'Удалить')}
              </button>
            </div>
          </article>
        ))}
      </div>
    </>
  );
}
