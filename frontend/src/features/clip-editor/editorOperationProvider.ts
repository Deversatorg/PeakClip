/** The page owns pending editor work. Closing the dialog only hides its UI;
 * the provider stays alive until the page's editor host is released. */
export function createEditorOperationProvider<T>() {
  let operations: T | null = null
  return {
    provide(create: () => T): T {
      if (operations === null) operations = create()
      return operations
    },
  }
}

export type EditorOperationProvider<T> = ReturnType<typeof createEditorOperationProvider<T>>
