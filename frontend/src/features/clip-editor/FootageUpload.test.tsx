import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import FootageUpload from './FootageUpload'

class MockXHR {
  static instances: MockXHR[] = []
  upload: { onprogress?: (event: { lengthComputable: boolean; loaded: number; total: number }) => void; onload?: () => void } = {}
  headers: Record<string, string> = {}
  status = 0
  responseText = ''
  onload?: () => void | Promise<void>
  onerror?: () => void
  onabort?: () => void
  open = vi.fn()
  setRequestHeader = vi.fn((name: string, value: string) => { this.headers[name] = value })
  send = vi.fn()
  abort = vi.fn(() => { this.onabort?.() })
  constructor() { MockXHR.instances.push(this) }
}

const props = { domKey: 'clip-1', visible: true, linksAllowed: true, uploadMb: 1, expanded: true,
  onStatus: vi.fn(), onAdded: vi.fn().mockResolvedValue(undefined) }

beforeEach(() => {
  MockXHR.instances = []
  vi.stubGlobal('XMLHttpRequest', MockXHR)
  props.onStatus.mockClear()
  props.onAdded.mockReset().mockResolvedValue(undefined)
})
afterEach(() => vi.unstubAllGlobals())

describe('FootageUpload', () => {
  it('P 83c7006: a dropped connection says the file may already be there', () => {
    const { container } = render(<FootageUpload {...props} />)
    fireEvent.change(container.querySelector<HTMLInputElement>('input[type="file"]')!,
      { target: { files: [new File(['x'], 'clip.mp4')] } })
    act(() => MockXHR.instances[0]!.onerror?.())
    expect(props.onStatus).toHaveBeenLastCalledWith(expect.stringMatching(/файл мог уже добавиться.*безопасно выбрать тот же файл/), 'error')
  })

  it('P e736932: a busy footage refusal is explained, other server text is kept', async () => {
    const { container } = render(<FootageUpload {...props} />)
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!
    for (const [detail, text] of [['footage_busy', 'Сейчас готовятся другие ролики'], ['Свой текст', 'Свой текст']] as const) {
      fireEvent.change(input, { target: { files: [new File(['x'], 'a.mp4')] } })
      const xhr = MockXHR.instances.at(-1)!
      xhr.status = 503
      xhr.responseText = JSON.stringify({ detail })
      await act(async () => xhr.onload?.())
      expect(props.onStatus).toHaveBeenLastCalledWith(expect.stringContaining(text), 'error')
    }
  })

  it('P 55ecc73: the hint names the size, the own-file limit and the retention', () => {
    render(<FootageUpload {...props} uploadMb={200} ownLimit={12} ownRetentionDays={5} />)
    expect(screen.getByText(/до 200 МБ; до 12 своих файлов.*через 5 суток/)).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/\{[nmd]\}/)
  })

  it('uploads the raw file with the legacy headers and resets the input for retry', async () => {
    const { container } = render(<FootageUpload {...props} />)
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!
    const file = new File(['video'], 'my clip.mp4', { type: 'video/mp4' })
    fireEvent.change(input, { target: { files: [file] } })
    const xhr = MockXHR.instances[0]!
    expect(input.value).toBe('')
    expect(xhr.open).toHaveBeenCalledWith('POST', '/api/footage/upload')
    expect(xhr.headers).toEqual({ 'Content-Type': 'application/octet-stream', 'X-Footage-Name': 'my%20clip.mp4' })
    expect(xhr.send).toHaveBeenCalledWith(file)
    act(() => xhr.upload.onprogress?.({ lengthComputable: true, loaded: 1, total: 2 }))
    expect(props.onStatus).toHaveBeenLastCalledWith('Загружаю: 50%', 'busy')
    xhr.status = 201
    xhr.responseText = '{"id":"new"}'
    await act(async () => xhr.onload?.())
    expect(props.onAdded).toHaveBeenCalledWith({ id: 'new' })
    expect(props.onStatus).toHaveBeenLastCalledWith('Добавлено в библиотеку.', 'success')
  })

  it('rejects oversized files and shows server upload errors', () => {
    const { container } = render(<FootageUpload {...props} />)
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!
    const large = new File([new Uint8Array(1024 * 1024 + 1)], 'large.mp4')
    fireEvent.change(input, { target: { files: [large] } })
    expect(MockXHR.instances).toHaveLength(0)
    expect(props.onStatus).toHaveBeenLastCalledWith('Файл больше 1 МБ.', 'error')

    fireEvent.change(input, { target: { files: [new File(['x'], 'bad.mov')] } })
    const xhr = MockXHR.instances[0]!
    xhr.status = 400
    xhr.responseText = '{"detail":"Unsupported media"}'
    act(() => { void xhr.onload?.() })
    expect(props.onStatus).toHaveBeenLastCalledWith('Unsupported media', 'error')
  })

  it('posts a trimmed link, disables during loading, clears on success, and shows API errors', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ id: 'linked' }) })
      .mockResolvedValueOnce({ ok: false, json: async () => ({ detail: 'Bad URL' }) })
    vi.stubGlobal('fetch', fetchMock)
    render(<FootageUpload {...props} />)
    const field = screen.getByLabelText('Ссылка на YouTube')
    expect(field).toHaveAttribute('maxLength', '500')
    fireEvent.change(field, { target: { value: '  https://youtu.be/example  ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Добавить по ссылке' }))
    await waitFor(() => expect(props.onAdded).toHaveBeenCalledWith({ id: 'linked' }))
    expect(fetchMock.mock.calls[0]?.[1]).toMatchObject({
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url: 'https://youtu.be/example' }),
    })
    expect(field).toHaveValue('')
    fireEvent.change(field, { target: { value: 'https://invalid.test' } })
    fireEvent.click(screen.getByRole('button', { name: 'Добавить по ссылке' }))
    await waitFor(() => expect(props.onStatus).toHaveBeenLastCalledWith('Bad URL', 'error'))
  })

  it('keeps requests alive across unmount so a replacement card can receive the result', async () => {
    let finishFetch: ((value: { ok: boolean; json: () => Promise<{ id: string }> }) => void) | undefined
    vi.stubGlobal('fetch', vi.fn(() => new Promise<{ ok: boolean; json: () => Promise<{ id: string }> }>(resolve => { finishFetch = resolve })))
    const { container, unmount } = render(<FootageUpload {...props} />)
    const fileInput = container.querySelector<HTMLInputElement>('input[type="file"]')!
    fireEvent.change(fileInput, { target: { files: [new File(['x'], 'x.mp4')] } })
    const xhr = MockXHR.instances[0]!
    fireEvent.change(screen.getByLabelText('Ссылка на YouTube'), { target: { value: 'https://youtu.be/x' } })
    fireEvent.click(screen.getByRole('button', { name: 'Добавить по ссылке' }))
    unmount()
    expect(xhr.abort).not.toHaveBeenCalled()
    xhr.status = 201
    xhr.responseText = '{"id":"uploaded"}'
    await act(async () => xhr.onload?.())
    await act(async () => finishFetch?.({ ok: true, json: async () => ({ id: 'late' }) }))
    expect(props.onAdded).toHaveBeenCalledWith({ id: 'uploaded' })
    expect(props.onAdded).toHaveBeenCalledWith({ id: 'late' })
  })

  it('keeps the server request but ignores its answer after the editor page leaves', async () => {
    const page = new AbortController()
    let finishFetch!: (value: { ok: boolean; json: () => Promise<{ id: string }> }) => void
    vi.stubGlobal('fetch', vi.fn(() => new Promise(resolve => { finishFetch = resolve })))
    const { container } = render(<FootageUpload {...props} pageSignal={page.signal} />)
    fireEvent.change(container.querySelector<HTMLInputElement>('input[type="file"]')!,
      { target: { files: [new File(['x'], 'clip.mp4')] } })
    const xhr = MockXHR.instances[0]!
    fireEvent.change(screen.getByLabelText('Ссылка на YouTube'), { target: { value: 'https://youtu.be/x' } })
    fireEvent.click(screen.getByRole('button', { name: 'Добавить по ссылке' }))
    page.abort()
    props.onStatus.mockClear()
    xhr.status = 201
    xhr.responseText = '{"id":"uploaded"}'
    await act(async () => xhr.onload?.())
    await act(async () => finishFetch({ ok: true, json: async () => ({ id: 'linked' }) }))
    expect(xhr.abort).not.toHaveBeenCalled()
    expect(props.onAdded).not.toHaveBeenCalled()
    expect(props.onStatus).not.toHaveBeenCalled()
  })

  it('ignores a completed request after the account changes', async () => {
    const { container } = render(<FootageUpload {...props} />)
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!
    fireEvent.change(input, { target: { files: [new File(['x'], 'x.mp4')] } })
    const xhr = MockXHR.instances[0]!
    window.dispatchEvent(new Event('peakclip:account'))
    xhr.status = 201
    xhr.responseText = '{"id":"other-account"}'
    await act(async () => xhr.onload?.())
    expect(props.onAdded).not.toHaveBeenCalled()
    expect(props.onStatus).not.toHaveBeenCalledWith('Добавлено в библиотеку.', 'success')
  })
})
