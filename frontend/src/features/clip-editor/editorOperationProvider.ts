/** The page owns pending editor work. Closing the dialog only hides its UI;
 * the provider stays alive until the page's editor host is released. */
export function createEditorOperationProvider<T>() {
  let operations: T | null = null
  let bound = false
  return {
    provide(create: () => T): T {
      if (bound) throw new Error('Editor operations are already bound to this page')
      operations = create()
      bound = true
      return operations
    },
  }
}

export type EditorOperationProvider<T> = ReturnType<typeof createEditorOperationProvider<T>>
