/* Сообщения внизу экрана: «Клип удалён — Отменить», исходы дорезки, отказы.
   Сообщение с «Отменить» живёт, пока его не снимут (remove), остальные
   уходят сами через hideAfterMs. */

export interface ClipToast {
  id: number
  text: string
  error: boolean
  /** Ключ отложенного удаления — у кнопки «Отменить»; пусто — кнопки нет. */
  undoKey: string
  undoLabel: string
  /** Сколько длится полоса «осталось передумать» у кнопки «Отменить». */
  undoMs: number
}

export interface ToastOptions {
  error?: boolean
  undoKey?: string
  undoLabel?: string
  undoMs?: number
}

export interface ToastHandle { remove(): void }

export function createToastStore(hideAfterMs = 6000) {
  let toasts: readonly ClipToast[] = []
  let next = 1
  const listeners = new Set<() => void>()
  const timers = new Map<number, ReturnType<typeof setTimeout>>()
  const publish = (list: readonly ClipToast[]) => {
    toasts = list
    listeners.forEach((listener) => listener())
  }
  const remove = (id: number) => {
    const timer = timers.get(id)
    if (timer) clearTimeout(timer)
    timers.delete(id)
    if (toasts.some((toast) => toast.id === id)) publish(toasts.filter((toast) => toast.id !== id))
  }
  return {
    show(text: string, options: ToastOptions = {}): ToastHandle {
      const id = next++
      const undoKey = options.undoKey || ''
      publish([...toasts, {
        id, text, error: !!options.error, undoKey,
        undoLabel: options.undoLabel || '', undoMs: options.undoMs || 0,
      }])
      if (!undoKey) timers.set(id, setTimeout(() => remove(id), hideAfterMs))
      return { remove: () => remove(id) }
    },
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    getSnapshot: () => toasts,
  }
}

export type ToastStore = ReturnType<typeof createToastStore>
