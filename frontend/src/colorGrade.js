/* Цветокор клипа. Сервер отдаёт те же умолчания и границы, которые принимает
   FFmpeg, поэтому интерфейс не держит вторую копию диапазонов. */

export const COLOR_FIELDS = ['brightness', 'contrast', 'saturation', 'gamma'];

export function colorDefaults(meta) {
  const values = meta && meta.color_grade && meta.color_grade.defaults;
  return values ? { ...values } : null;
}

export function parseColorGrade(raw) {
  if (typeof raw === 'string') {
    try { raw = JSON.parse(raw); } catch { return null; }
  }
  if (!raw || typeof raw !== 'object') return null;
  const out = {};
  for (const name of COLOR_FIELDS) {
    const value = Number(raw[name]);
    if (Number.isFinite(value)) out[name] = value;
  }
  return Object.keys(out).length ? out : null;
}

export function pickColorGrade(values) {
  if (!values) return null;
  const out = {};
  for (const name of COLOR_FIELDS) {
    const value = Number(values[name]);
    if (Number.isFinite(value)) out[name] = value;
  }
  return out;
}

/* CSS и FFmpeg используют разные формулы яркости/гаммы. Для интерактивного
   предпросмотра важны направление и величина изменения; финальный кадр точно
   считает FFmpeg. Гамма добавляется мягким множителем яркости средних тонов. */
/** @param {object|null} [baked] */
export function previewFilter(values, baked = null) {
  if (!values) return '';
  const base = baked || { brightness: 0, contrast: 1, saturation: 1, gamma: 1 };
  const brightness = Math.max(0.05,
    ((1 + Number(values.brightness || 0)) / Math.max(0.05, 1 + Number(base.brightness || 0))) *
    Math.pow(Number(values.gamma || 1) / Math.max(0.05, Number(base.gamma || 1)), 0.35));
  const contrast = Math.max(0, Number(values.contrast || 1) /
    Math.max(0.05, Number(base.contrast || 1)));
  const saturation = Math.max(0, Number(values.saturation ?? 1) /
    Math.max(0.05, Number(base.saturation ?? 1)));
  return `brightness(${brightness.toFixed(3)}) contrast(${contrast.toFixed(3)}) ` +
         `saturate(${saturation.toFixed(3)})`;
}
