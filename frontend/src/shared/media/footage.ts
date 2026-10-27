/* Вставка под клипом, вкладка «Вставка»: то, что считается без браузера.

   Второе видео (нарезка мыла, GTA, Subway Surfers или своё) встаёт полосой под
   клипом или над ним. Здесь — как предпросмотр делит кадр на холсте
   (footageGeometry, footageBand, footageCover, footagePlacement), где должен
   быть ролик на каждой секунде клипа (footageClock, footageDrift,
   footageCatchUp) и где лежит чистый мастер вертикали (footageCleanUrl).
   Холст обязан резать кадр так же, как ffmpeg при прожиге (jobs/rerender.py:
   split_heights, footage_graph), иначе предпросмотр врёт.

   Только числа, строки и чистые функции — без DOM и глобалов. Плеер, холст и
   ролик остаются в legacy.js: он читает их размеры и время и отдаёт числа сюда. */

/** Где стоит вставка относительно клипа. */
export type FootagePosition = 'top' | 'bottom'

/** Раскладка вставки: всё, что меняет кадр в файле. */
export interface FootageLayout {
  position: FootagePosition
  /** Доля кадра под вставку. */
  share: number
  /** Какая полоса клипа остаётся в кадре: 0 — верхняя, 1 — нижняя. */
  focus: number
  /** С какой секунды ролика вставка начинается. */
  start: number
  /** Громкость вставки, 0…1. */
  volume: number
  /** Масштаб ролика; нет поля или 1 — «с заполнением». */
  scale?: number
}

/** Выбранная вставка клипа: ролик из библиотеки и его раскладка. */
export interface FootagePick extends FootageLayout {
  id: string
  title?: string
  /** 'own' — загружено человеком, остальное — библиотека. */
  kind?: string
  /** Нет поля — видео. */
  media_type?: 'video' | 'image'
  /** Длина ролика, секунды. */
  duration?: number
  /** Рабочая копия ролика готова. */
  ready?: boolean
  hasAudio?: boolean
}

/** Поля выбора, у которых есть умолчание. */
type FootageDefaults = Required<
  Pick<FootagePick, 'position' | 'share' | 'focus' | 'start' | 'volume' | 'scale' | 'media_type'>
>

/**
 * Умолчания: ими дополняется выбор, у которого поля нет, — прочитанный из памяти
 * браузера и новый.
 */
export const FOOTAGE_DEFAULTS: Readonly<FootageDefaults> = {
  position: 'bottom',
  share: 0.45,
  focus: 0.5,
  start: 0,
  volume: 0,
  scale: 1,
  media_type: 'video',
}

/** Раскладка холста: где полоса клипа и где ролик. */
export interface FootageFrame {
  clipY: number
  clipH: number
  footY: number
  footH: number
}

/** Какую часть кадра показать: прямоугольник источника для drawImage. */
export interface FootageCrop {
  sx: number
  sy: number
  sw: number
  sh: number
}

/** Где рисовать ролик на холсте (dest для drawImage) и нужна ли размытая подложка. */
export interface FootageDest {
  dx: number
  dy: number
  dw: number
  dh: number
  fill: boolean
}

/**
 * Где должен быть ролик вставки, когда клип на секунде clipTime: ролик идёт по
 * кругу с секунды start. Длина ролика ещё не известна — минута.
 */
export function footageClock(start: number, clipTime: number, duration?: number | null): number {
  const length = Math.max(0.1, Number(duration) || 60)
  return ((((Number(start) || 0) + (Number(clipTime) || 0)) % length) + length) % length
}

/**
 * Чистый мастер вертикали лежит рядом с ней под именем *.clean.mp4. У ссылки
 * хранилища (подписанной) такого соседа не вывести — тогда пусто.
 */
export function footageCleanUrl(url: string | null | undefined): string {
  const [noHash = ''] = String(url || '').split('#')
  const [path = ''] = noHash.split('?')
  if (!path.startsWith('/files/') || !/\.mp4$/i.test(path) || /\.clean\.mp4$/i.test(path)) return ''
  return path.replace(/\.mp4$/i, '.clean.mp4')
}

/**
 * Раскладка холста W x H: где полоса клипа и где ролик. Ширина в расчёте не
 * участвует: полосы идут во всю ширину.
 */
export function footageGeometry(
  _width: number,
  height: number,
  pick: Pick<FootageLayout, 'share' | 'position'>,
): FootageFrame {
  const footH = height * (Number(pick.share) || 0.45)
  const clipH = height - footH
  const bottom = pick.position !== 'top'
  return { clipY: bottom ? 0 : footH, clipH, footY: bottom ? clipH : 0, footH }
}

/**
 * Какую часть кадра клипа (vw x vh) показать в полосе width x bandH: во всю
 * ширину, высота — сколько влезает, сдвиг по высоте — focus. Как crop в ffmpeg.
 */
export function footageBand(
  vw: number,
  vh: number,
  width: number,
  bandH: number,
  focus: number | null | undefined,
): FootageCrop {
  const sh = Math.min(vh, (bandH * vw) / Math.max(1, width))
  return { sx: 0, sy: (vh - sh) * Math.min(1, Math.max(0, Number(focus) || 0)), sw: vw, sh }
}

/**
 * Ролик w x h «с заполнением» в окно width x height, обрезка по центру. Как
 * scale=…:force_original_aspect_ratio=increase,crop в ffmpeg.
 */
export function footageCover(w: number, h: number, width: number, height: number): FootageCrop {
  const scale = Math.max(width / w, height / h)
  const sw = width / scale
  const sh = height / scale
  return { sx: (w - sw) / 2, sy: (h - sh) / 2, sw, sh }
}

/**
 * Ролик w x h в окне width x height с масштабом zoom, по центру.
 *
 * zoom 1 — «с заполнением» (как без масштаба); больше 1 — крупнее, края
 * уходят за окно поровну. Меньше 1 — ролик мельче окна и виден целиком или
 * почти: по краям остаётся место, его заполняет размытая копия того же ролика
 * (fill), как размытые поля у вертикали. Где на холсте рисуется сам ролик —
 * dx, dy, dw, dh; он может выходить за окно, лишнее срезает рамка окна. Та же
 * арифметика — в jobs/rerender.py (footage_graph).
 */
export function footagePlacement(
  w: number,
  h: number,
  width: number,
  height: number,
  zoom?: number | null,
): FootageDest {
  const scale = Math.max(width / w, height / h) * (Number(zoom) || 1)
  const dw = w * scale
  const dh = h * scale
  return {
    dx: (width - dw) / 2,
    dy: (height - dh) / 2,
    dw,
    dh,
    fill: dw < width - 0.5 || dh < height - 0.5,
  }
}

/**
 * На сколько ролик должен уйти вперёд (минус — назад), с учётом круга: на
 * стыке 59,9 и 0,1 — это 0,2 с, а не минута.
 */
export function footageDrift(want: number, now: number, duration?: number | null): number {
  let drift = want - now
  const length = Number(duration) || 0
  if (length > 0) {
    if (drift > length / 2) drift -= length
    else if (drift < -length / 2) drift += length
  }
  return drift
}

/** Скорость ролика, чтобы догнать клип за пару секунд: не больше ±40%. */
export function footageCatchUp(drift: number): number {
  if (Math.abs(drift) < 0.04) return 1
  return Math.min(1.4, Math.max(0.6, 1 + drift * 0.8))
}
