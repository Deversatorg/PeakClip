// @vitest-environment node
import { describe, expect, it } from 'vitest'
import catalogSource from '../../../docs/superpowers/plans/legacy-migration/40-api-responses.md?raw'
import indexSource from '../../test/fixtures/api/index.json?raw'

// Сверка каталога маршрутов (docs/.../40-api-responses.md, раздел 3) с манифестом
// эталонов (frontend/test/fixtures/api/index.json), §5.1 и §5.6 того же документа:
// у каждого маршрута каталога есть эталон, запись «ещё не снято» (pending) или
// исключение с причиной. Манифест пишет app/tools/capture_api_fixtures.py, каталог
// правят руками; тест ловит расхождение в обе стороны.
//
// Python-тест здесь не годился бы: образ тестов видит только app/ и frontend/, а
// каталог лежит в docs/. Vitest работает в репозитории целиком, как и CI.

interface ManifestRecord {
  id: string
  file: string | null
  route: string
  method: string
  path: string
  scenario: string | null
  status: number | null
  source: string
  kind: string
  notes: string
}

interface ManifestException {
  route: string
  method: string
  path: string
  source: string
  reason: string
}

interface Manifest {
  version: number
  records: ManifestRecord[]
  exceptions: ManifestException[]
  skipped: { route: string; scenario: string; source: string; reason: string }[]
}

interface Fixture {
  meta: { id: string; source: string; route: string; scenario: string; sha: string; capturedAt: string }
  request: { method: string; path: string; headers: Record<string, string> }
  response: { status: number; headers: Record<string, string | string[]> }
}

const AREAS = ['auth', 'runs', 'jobs', 'clips', 'renders', 'versions', 'exports', 'account', 'footage', 'music', 'lab', 'system']
const KINDS = ['json', 'text', 'binary', 'redirect', 'empty', 'pending']

// Сколько осталось снять. Снял маршрут — уменьши число и поправь §5.7 документа:
// тест нарочно не даёт числу уйти молча.
const REMAINING = 65

// Строки каталога без собственного пути: они описывают одну и ту же запасную
// страницу приложения (`/{path:path}`, spa.py). Ключ — ячейка как в документе.
const CATALOG_ALIASES: Record<string, string[]> = {
  '`GET /api/<что угодно>`': ['GET /{}'],
  '`POST`, `PUT`, `PATCH`, `DELETE` на неизвестный путь': ['POST /{}', 'PUT /{}', 'PATCH /{}', 'DELETE /{}'],
  '`GET` и `HEAD` не под `/api`': ['GET /{}', 'HEAD /{}'],
}

/** Ключ маршрута для сверки: имена параметров в документе и в коде различаются. */
function routeKey(method: string, path: string): string {
  return `${method} ${path.replace(/\{[^}]*\}/g, '{}')}`
}

/** Маршруты раздела 3 (M): от «## 3.» до «### 3.8». Ключ → ячейка документа. */
function catalogRoutes(source: string): Map<string, string> {
  const from = source.indexOf('\n## 3. Каталог маршрутов M')
  const to = source.indexOf('\n### 3.8')
  if (from < 0 || to < from) throw new Error('в документе нет раздела 3 или подраздела 3.8')
  const found = new Map<string, string>()
  for (const line of source.slice(from, to).split('\n')) {
    if (!line.startsWith('|')) continue
    const cell = (line.split('|')[1] ?? '').trim()
    const spans = [...cell.matchAll(/`([^`]+)`/g)].map(match => match[1] ?? '')
    if (spans.length === 0) continue   // шапка и разделитель таблицы

    const alias = CATALOG_ALIASES[cell]
    if (alias) {
      for (const key of alias) found.set(key, cell)
      continue
    }
    // «`GET` и `HEAD /files/{path}`»: голые методы делят путь с последним.
    const methods = spans.filter(span => /^[A-Z]+$/.test(span))
    const full = spans.find(span => /^[A-Z]+ \/\S*$/.test(span))
    if (!full) throw new Error(`строка каталога не разобрана: ${cell}`)
    const [method = '', rawPath = ''] = full.split(' ')
    const path = rawPath.split('?')[0] ?? ''   // «/api/music/search?q=»: запрос — подсказка читателю
    if (path.includes('...') || path.includes('<')) throw new Error(`путь в каталоге неполный: ${cell}`)
    for (const name of new Set([...methods, method])) found.set(routeKey(name, path), cell)
  }
  return found
}

const manifest = JSON.parse(indexSource) as Manifest
const fixtureFiles = import.meta.glob<string>('../../test/fixtures/api/*/**/*.json', {
  query: '?raw',
  import: 'default',
  eager: true,
})
const fixtureByPath = new Map(
  Object.entries(fixtureFiles).map(([path, text]) => [path.replace('../../test/fixtures/api/', ''), text]),
)
const catalog = catalogRoutes(catalogSource)

const captured = manifest.records.filter(record => record.kind !== 'pending')
const pending = manifest.records.filter(record => record.kind === 'pending')
const mainRecords = manifest.records.filter(record => record.source === 'm')
const mainCaptured = mainRecords.filter(record => record.kind !== 'pending')
const mainPending = mainRecords.filter(record => record.kind === 'pending')
// По `route` (шаблон пути из кода), а не по `path`: у снятых записей путь — настоящий запрос.
const keyOf = (item: { route: string }) => {
  const [method = '', path = ''] = item.route.split(' ')
  return routeKey(method, path)
}

describe('каталог маршрутов и манифест эталонов', () => {
  it('каталог разобран: все строки раздела 3 дали маршруты', () => {
    expect(catalog.size).toBeGreaterThan(90)
    expect(catalog.has('DELETE /api/jobs/{}/clips/{}')).toBe(true)
    expect(catalog.has('HEAD /files/{}')).toBe(true)       // «`GET` и `HEAD /files/{path}`»
    expect(catalog.has('POST /api/runs/{}/candidates/{}/versions/{}/ratings')).toBe(true)
    expect(catalog.has('PATCH /{}')).toBe(true)            // запасная страница
  })

  it('у каждого маршрута каталога есть эталон, запись «ещё не снято» или исключение', () => {
    const known = new Set([...mainRecords, ...manifest.exceptions.filter(item => item.source === 'm')].map(keyOf))
    const missing = [...catalog.keys()].filter(key => !known.has(key))
    expect(missing, 'маршруты каталога, о которых манифест молчит (запустите capture_api_fixtures.py)').toEqual([])
  })

  it('в манифесте нет маршрутов, которых нет в каталоге', () => {
    const extra = mainRecords.map(keyOf).filter(key => !catalog.has(key))
    expect(new Set(extra), 'маршруты приложения без строки в разделе 3 документа').toEqual(new Set())
  })

  it('исключение и пропущенный сценарий всегда с причиной', () => {
    for (const item of manifest.exceptions) expect(item.reason.length, item.route).toBeGreaterThan(20)
    for (const item of manifest.skipped) expect(item.reason.length, `${item.route} [${item.scenario}]`).toBeGreaterThan(20)
    const routes = new Set(manifest.records.map(record => record.route))
    for (const item of manifest.skipped) expect(routes.has(item.route), item.route).toBe(true)
  })

  it('маршрут не бывает одновременно снятым и «ещё не снято»', () => {
    for (const source of new Set(manifest.records.map(record => record.source))) {
      const done = new Set(captured.filter(record => record.source === source).map(keyOf))
      const left = pending.filter(record => record.source === source).map(keyOf)
      expect(left.filter(key => done.has(key))).toEqual([])
      expect(new Set(left).size).toBe(left.length)
    }
  })

  it(`осталось снять ${REMAINING} из ${catalog.size} маршрутов каталога`, () => {
    const done = new Set(mainCaptured.map(keyOf))
    const left = new Set(mainPending.map(keyOf))
    expect(done.size + left.size).toBe(catalog.size)
    expect(left.size, 'снято больше (или меньше), чем записано в REMAINING: поправьте число и §5.7 документа').toBe(REMAINING)
    expect(pending.every(record => record.file === null && record.scenario === null)).toBe(true)
  })

  it('production хранит собственные маршруты и не подменяет ими покрытие M', () => {
    const production = manifest.records.filter(record => record.source === 'p')
    expect(new Set(production.map(keyOf)).size).toBe(103)
    expect(production.filter(record => record.kind !== 'pending')).toHaveLength(10)
  })
})

describe('файлы эталонов', () => {
  it('у каждой записи есть файл, и каждый файл есть в манифесте', () => {
    const listed = captured.map(record => record.file)
    expect(listed.every(file => typeof file === 'string' && fixtureByPath.has(file))).toBe(true)
    expect(new Set(listed).size).toBe(listed.length)
    const unlisted = [...fixtureByPath.keys()].filter(path => !listed.includes(path))
    expect(unlisted, 'файлы без записи в index.json').toEqual([])
  })

  it('имя и каталог файла по §5.5, запись манифеста совпадает с самим файлом', () => {
    for (const record of captured) {
      const file = JSON.parse(fixtureByPath.get(record.file ?? '') ?? 'null') as Fixture | null
      expect(file, record.id).not.toBeNull()
      if (!file) continue
      const [source = '', area = '', name = ''] = (record.file ?? '').split('/')
      expect(['m', 'p', 'synthetic'], record.id).toContain(source)
      expect(AREAS, record.id).toContain(area)
      expect(KINDS, record.id).toContain(record.kind)

      const tail = record.route.split(' ')[1]?.replace(/^\/api\//, '').replace(/^\//, '') ?? ''
      const stem = `${record.method.toLowerCase()}__${tail.replace(/\{(\w+)(?::\w+)?\}/g, '$1').replaceAll('/', '.')}__${record.scenario}`
      expect(name, record.id).toBe(`${stem}.json`)
      expect(record.id).toBe(`${source}.${area}.${stem}`)

      expect(file.meta.id, record.id).toBe(record.id)
      expect(file.meta.source).toBe(record.source)
      expect(file.meta.route).toBe(record.route)
      expect(file.meta.scenario).toBe(record.scenario)
      expect(file.request.method).toBe(record.method)
      expect(file.request.path).toBe(record.path)
      expect(file.response.status).toBe(record.status)
      expect(file.meta.sha.length, `${record.id}: коммит бэкенда`).toBeGreaterThanOrEqual(7)
      expect(file.meta.capturedAt).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    }
  })

  it('в эталонах нет того, что должна убрать нормализация', () => {
    const uuid = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i
    const isoTime = /\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}/
    const email = /[\w.+-]+@[\w-]+\.[\w.-]+/
    for (const [path, text] of fixtureByPath) {
      const file = JSON.parse(text) as Fixture
      // meta (пометки автора, дата снятия) не нормализуется, остальное — да.
      const body = JSON.stringify({ request: file.request, response: file.response })
      expect(body, `${path}: идентификатор`).not.toMatch(uuid)
      expect(body, `${path}: время`).not.toMatch(isoTime)
      expect(body, `${path}: e-mail`).not.toMatch(email)
      // Куки — только имена: значение сессии в репозиторий не попадает.
      const cookie = file.request.headers['cookie']
      if (cookie) expect(cookie, path).toMatch(/^[\w-]+=<redacted>(; [\w-]+=<redacted>)*$/)
      const setCookie = file.response.headers['set-cookie']
      if (setCookie) {
        expect(Array.isArray(setCookie), path).toBe(true)
        for (const name of setCookie) expect(name, path).toMatch(/^[\w-]+$/)
      }
    }
  })
})
