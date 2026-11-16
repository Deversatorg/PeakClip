/* Панель «Выбрать момент» (этап 6, порция 6.3б; вынесено из legacy.js без
   изменения поведения).

   Свободные моменты прогона (GET /api/jobs/{id}/moments): время, сила,
   несколько сообщений чата. Из панели момент добавляется в конец набора или
   ставится вместо выбранного клипа. Здесь — открыта ли панель и с каким
   списком, какой ответ ещё ждут (поздний ответ после закрытия или смены
   прогона не рисуется) и что делает нажатие «Добавить» или «Заменить».

   Узел панели, тексты, отправка операций и сообщения — на странице. Список
   рисуется через неё же (showList): подписи и клипы для замены знает она. */

import type { FreeMoment, MomentsReply } from '../../shared/api/moments'

/** Узел #clipMoments: скрыт, пока панель закрыта. */
export interface MomentsBox { hidden: boolean }

/** Что нарисовать в панели, кроме списка (список строит страница). */
export type MomentsNote = { kind: 'loading' | 'error'; text: string }

export interface MomentsControl { disabled: boolean; focus?(): void }

/** Строка момента .clipmoment с data-candidate-id. */
export interface MomentsRow {
  dataset: { candidateId?: string }
  querySelector(selector: string): (MomentsControl & { value?: string }) | null
  querySelectorAll(selector: string): ArrayLike<MomentsControl>
}

export interface MomentsPanelPorts<View = unknown> {
  box(): MomentsBox | null
  /** Кнопка «Выбрать момент»: ей ставится aria-expanded. */
  button(): { setAttribute(name: string, value: string): void } | null
  /** Прогон на экране сейчас. */
  job(): string | null
  fetch(jobId: string | null): Promise<MomentsReply>
  draw(box: MomentsBox, view: MomentsNote | View): void
  clear(box: MomentsBox): void
  /** Перевод страницы на момент вызова: ответ рисуется на языке запроса. */
  texts(): (key: string, fallback: string) => string
  /** Нарисованный страницей список (renderMomentList → show). */
  showList(list: FreeMoment[]): void
  /** Вид списка: строки, подписи, клипы для замены. */
  listView(list: FreeMoment[]): View
  signIn(): void
  /** Заменить клип target моментом; ответ 202 или null (отказ уже объяснён). */
  replace(target: string, candidate: string | undefined): Promise<unknown>
  /** Добавить момент в конец набора; ответ 202 или null. */
  add(candidate: string | undefined): Promise<unknown>
  /** Добавление принято: сказать, где появится клип. */
  added(): void
}

export interface MomentsPanel {
  /** Список на панели; null — панель закрыта или ещё грузится в первый раз. */
  readonly list: FreeMoment[] | null
  close(): void
  /** Invalidate in-flight work without touching a panel now owned by another page. */
  dispose(): void
  toggle(): void
  load(): Promise<void>
  /** Нарисовать список и запомнить его. */
  show(list: FreeMoment[]): void
  pick(button: { closest(selector: string): MomentsRow | null }, kind: 'add' | 'replace'): Promise<void>
}

export function createMomentsPanel<View>(ports: MomentsPanelPorts<View>): MomentsPanel {
  let list: FreeMoment[] | null = null
  // Номер последней загрузки: ответ старой загрузки уже никому не нужен.
  let token = 0
  let disposed = false

  function close(): void {
    if (disposed) return
    token++
    list = null
    const box = ports.box()
    if (box && !box.hidden) { box.hidden = true; ports.clear(box) }
    const btn = ports.button()
    if (btn) btn.setAttribute('aria-expanded', 'false')
  }

  function toggle(): void {
    if (disposed) return
    const box = ports.box()
    if (!box) return
    if (!box.hidden) { close(); return }
    box.hidden = false
    const btn = ports.button()
    if (btn) btn.setAttribute('aria-expanded', 'true')
    void load()
  }

  async function load(): Promise<void> {
    if (disposed) return
    const box = ports.box()
    if (!box || box.hidden) return
    const say = ports.texts()
    const mine = ++token
    const jobId = ports.job()
    if (!list) ports.draw(box, { kind: 'loading', text: say('js_moments_loading', 'Загружаю моменты…') })
    const reply = await ports.fetch(jobId)
    if (disposed || mine !== token || jobId !== ports.job()) return
    if (reply.kind === 'signin') { close(); ports.signIn(); return }
    if (reply.kind === 'failed') {
      ports.draw(box, { kind: 'error', text: say('js_moments_err', 'Не удалось загрузить моменты. Попробуйте ещё раз.') })
      return
    }
    ports.showList(reply.moments)
  }

  function show(next: FreeMoment[]): void {
    if (disposed) return
    const box = ports.box()
    if (!box) return
    list = next
    ports.draw(box, ports.listView(next))
  }

  async function pick(button: { closest(selector: string): MomentsRow | null }, kind: 'add' | 'replace'): Promise<void> {
    if (disposed) return
    const row = button.closest('.clipmoment')
    if (!row) return
    const candidate = row.dataset.candidateId
    let target = ''
    if (kind === 'replace') {
      const field = row.querySelector('.clipmoment__target')
      target = field ? field.value || '' : ''
      if (!target) { if (field && field.focus) field.focus(); return }
    }
    const controls = Array.from(row.querySelectorAll('button, select'))
    controls.forEach(el => { el.disabled = true })
    const data = kind === 'replace' ? await ports.replace(target, candidate) : await ports.add(candidate)
    if (disposed) return
    if (data && kind === 'add') ports.added()
    if (data && list) {
      ports.showList(list.filter(m => String(m.candidate_id) !== candidate))
    } else {
      controls.forEach(el => { el.disabled = false })
    }
  }

  return {
    get list() { return list },
    close,
    dispose() { disposed = true; token++; list = null },
    toggle,
    load,
    show,
    pick,
  }
}
