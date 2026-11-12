/* Квоты глазами человека: остаток, цена записи, отказы тарифа (этап 5).

   Чистые функции без DOM — их проверяет app/tests/test_account_ui.cjs. Сервер
   отвечает числами и кодом, а слова собираются здесь: так переключатель языка
   работает и для отказов, а «превышен лимит» без чисел не появится нигде.

   Счёт минут повторяет app/jobs/quota.py (billable_minutes). Если они
   разойдутся, форма пообещает одно, а воркер спишет другое — поэтому правило
   записано в обоих местах одинаково и проверено тестом с обеих сторон. */

const fallbackT = (_key, fallback) => fallback;

/* «4 ч 10 мин» — так остаток читается без калькулятора. */
export function humanMinutes(minutes, t = fallbackT) {
  const total = Math.max(0, Math.round(Number(minutes) || 0));
  const hours = Math.floor(total / 60);
  const rest = total % 60;
  const h = t('quota_h', 'ч');
  const m = t('quota_min', 'мин');
  if (hours && rest) return `${hours} ${h} ${rest} ${m}`;
  if (hours) return `${hours} ${h}`;
  return `${rest} ${m}`;
}

/* Сколько минут записи уйдёт в работу: пропущенные начало и конец не
   считаются, округление вверх, меньше минуты не бывает. */
export function billableMinutes(durationSeconds, ignoreStart = 0, ignoreEnd = 0) {
  const seconds = Math.max(0, (Number(durationSeconds) || 0)
    - (Number(ignoreStart) || 0) - (Number(ignoreEnd) || 0));
  return Math.max(1, Math.ceil(seconds / 60));
}

const MONTHS_RU = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля',
  'августа', 'сентября', 'октября', 'ноября', 'декабря'];

/* «1 октября» — дата сброса остатка. */
export function resetLabel(iso, lang = 'ru') {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  if (lang === 'ru') return `${date.getUTCDate()} ${MONTHS_RU[date.getUTCMonth()]}`;
  return date.toLocaleDateString(lang, { day: 'numeric', month: 'long', timeZone: 'UTC' });
}

/* Строка под кнопкой запуска.

   Возвращает { level, text }: level — 'ok', 'warn' или 'block'. block —
   запись в тариф заведомо не влезет, и запускать её незачем: воркер всё
   равно откажет, только позже. */
export function quotaHint(quota, durationSeconds, ignore = {}, t = fallbackT, lang = 'ru') {
  if (!quota) return null;
  // Режим разработчика: сервер снял лимиты — считать и запрещать нечего.
  if (quota.unlimited) {
    return { level: 'ok', text: t('quota_dev', 'Режим разработчика: лимиты тарифа не действуют.') };
  }
  const remaining = Number(quota.remainingMinutes) || 0;
  const monthly = Number(quota.plan && quota.plan.monthlyMinutes) || 0;
  const resets = resetLabel(quota.resetsAt, lang);
  const left = humanMinutes(remaining, t);

  if (remaining <= 0) {
    return {
      level: 'block',
      text: t('quota_empty', 'Минуты на этот месяц закончились. Остаток обновится {date}.')
        .replace('{date}', resets),
    };
  }

  if (durationSeconds) {
    const recordMinutes = Number(durationSeconds) / 60;
    const maxVod = Number(quota.plan && quota.plan.maxVodMinutes) || 0;
    if (maxVod && recordMinutes > maxVod) {
      return {
        level: 'block',
        text: t('quota_too_long', 'Запись длится {len}, а тариф берёт записи до {max}.')
          .replace('{len}', humanMinutes(recordMinutes, t))
          .replace('{max}', humanMinutes(maxVod, t)),
      };
    }
    const needed = billableMinutes(durationSeconds, ignore.start, ignore.end);
    if (needed > remaining) {
      return {
        level: 'block',
        text: t('quota_not_enough', 'Этой записи нужно {need}, а в остатке {left}. Остаток обновится {date}.')
          .replace('{need}', humanMinutes(needed, t))
          .replace('{left}', left)
          .replace('{date}', resets),
      };
    }
    return {
      level: needed > remaining * 0.8 ? 'warn' : 'ok',
      text: t('quota_will_take', 'Эта запись займёт {need} из оставшихся {left}.')
        .replace('{need}', humanMinutes(needed, t))
        .replace('{left}', left),
    };
  }

  return {
    level: remaining < monthly * 0.2 ? 'warn' : 'ok',
    text: t('quota_left', 'В этом месяце осталось {left} видео из {total}. Обновится {date}.')
      .replace('{left}', left)
      .replace('{total}', humanMinutes(monthly, t))
      .replace('{date}', resets),
  };
}

/* Значение для подстановки в текст; нет значения — null. Качество приходит
   строкой («720p»), поэтому здесь годится любая непустая строка. */
function shown(value) {
  if (typeof value === 'number') return Number.isFinite(value) ? String(value) : null;
  if (typeof value === 'string' && value.trim()) return value.trim();
  return null;
}

/* Число клипов для подстановки; не число — null (как limitOf в clipRefusals). */
function count(value) {
  const text = shown(value);
  return text !== null && Number.isFinite(Number(text)) ? text : null;
}

/* Текст отказа 402. Сервер присылает код и числа; незнакомый код — общий
   текст, а не пустая полоса ошибки. Нет числа в отказе — текст без него, а не
   «до undefined клипов». */
export function quotaErrorText(detail, t = fallbackT, lang = 'ru') {
  if (!detail || typeof detail !== 'object') return String(detail || '');
  const date = resetLabel(detail.resetsAt, lang);
  const generic = () => t('quota_err_generic', 'Тариф не покрывает этот запуск.');
  switch (detail.code) {
    case 'plan_clips': {
      const allowed = count(detail.allowed);
      const requested = count(detail.requested);
      if (allowed === null) return generic();
      if (requested === null) {
        return t('js_ops_err_plan_clips', 'По тарифу в прогоне может быть до {n} клипов.').replace('{n}', allowed);
      }
      return t('quota_err_clips', 'Тариф нарезает до {n} клипов за прогон, а выбрано {req}.')
        .replace('{n}', allowed).replace('{req}', requested);
    }
    case 'plan_clip_ops': {
      // Дорезка и замена клипов готового прогона (jobs/quota.check_clip_ops).
      const allowed = count(detail.allowed);
      if (allowed === null) {
        return t('js_ops_err_plan_ops_any', 'Замены и добавления по тарифу в этом прогоне закончились.');
      }
      return t('js_ops_err_plan_ops', 'По тарифу в прогоне до {n} замен и добавлений — они закончились.')
        .replace('{n}', allowed);
    }
    case 'plan_resolution': {
      const allowed = shown(detail.allowed);
      const requested = shown(detail.requested);
      if (allowed === null || requested === null) return generic();
      return t('quota_err_res', 'Качество {req} — в платном тарифе. Сейчас доступно до {n}.')
        .replace('{req}', requested).replace('{n}', allowed);
    }
    case 'quota_exhausted':
      return t('quota_empty', 'Минуты на этот месяц закончились. Остаток обновится {date}.')
        .replace('{date}', date);
    case 'storage_exhausted':
      return t('quota_storage_empty',
        'Лимит хранения готовых клипов исчерпан. Удалите старые нарезки или дождитесь их очистки.');
    default:
      return generic();
  }
}
