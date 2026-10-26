import { configDefaults, defineConfig, mergeConfig } from 'vitest/config'
import viteConfig from './vite.config.js'

// Настройки тестов — отдельным файлом, не в vite.config.js: образ копирует в
// сборку index.html, vite.config.js, public/ и src/ (app/Dockerfile), и сборке
// тестовые настройки ни к чему. Плагины и прочее общее берётся из vite.config.js.
export default mergeConfig(
  viteConfig,
  defineConfig({
    test: {
      environment: 'jsdom',
      // Строго свои файлы: у production рядом лежат Node-тесты в tests/
      // (`node --test`), Vitest их подхватывать не должен — и наоборот.
      include: ['src/**/*.test.{ts,tsx}'],
      exclude: [...configDefaults.exclude, 'tests/**'],
      setupFiles: ['./src/test/setup.ts'],
      // Browser-like suites create many jsdom instances; bounded workers keep
      // timer assertions stable on small CI runners under parallel jobs.
      maxWorkers: 2,
      // Заглушки не переживают тест: подменённый fetch или таймер одного теста
      // не должен попасть в следующий.
      restoreMocks: true,
      unstubGlobals: true,
    },
  }),
)
