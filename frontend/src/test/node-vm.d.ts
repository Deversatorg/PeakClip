// Типы Node в проект не подключены (tsconfig: types — только vite/client; с
// ними setTimeout и прочее двоилось бы с DOM). Помощнику legacySlice нужны два
// вызова vm — их и описываем.
declare module 'node:vm' {
  export function createContext<T extends object>(sandbox: T): T
  export function runInContext(code: string, contextifiedObject: object): unknown
}
