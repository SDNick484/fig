import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import type { Source } from './engine'
import { settled } from './fakeAudio'
import { createPreloader, MAX_PRELOAD_BYTES } from './preload'

const source = (n: number, more: Partial<Source> = {}): Source => ({
  trackId: n,
  rowKey: `row${n}`,
  url: `/api/stream/${n}/original`,
  mime: 'audio/mpeg',
  bytes: 4,
  ...more,
})

function setup() {
  const requests: { url: string; signal: AbortSignal; headers: Headers;
    answer: (response: Response) => void; fail: () => void }[] = []
  const live = new Set<string>()
  const blobs: Blob[] = []
  const preloader = createPreloader({
    fetch: (input, init) =>
      new Promise((resolve, reject) => {
        requests.push({
          url: input as string,
          signal: init!.signal!,
          headers: new Headers(init!.headers),
          answer: resolve,
          fail: () => reject(new TypeError('Failed to fetch')),
        })
        init!.signal!.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
      }),
    createObjectURL: (blob) => {
      blobs.push(blob)
      const url = `blob:${blobs.length}`
      live.add(url)
      return url
    },
    revokeObjectURL: (url) => void live.delete(url),
    timers: {
      setTimeout: (run, ms) => window.setTimeout(run, ms),
      clearTimeout: (id) => window.clearTimeout(id),
    },
  })
  return { preloader, requests, live, blobs }
}

describe('the download of the next track', () => {
  test('waits for permission, and hands over a blob URL with the right type', async () => {
    const { preloader, requests, live, blobs } = setup()
    preloader.set(source(1))
    expect(requests).toHaveLength(0)
    preloader.resume()
    preloader.resume()
    expect(requests.map((r) => r.url)).toEqual(['/api/stream/1/original'])
    expect(requests[0]!.headers.get('X-Requested-With')).toBe('XMLHttpRequest')
    requests[0]!.answer(new Response('song'))
    await vi.waitFor(() => expect(live.size).toBe(1))
    expect(blobs[0]!.type).toBe('audio/mpeg')
    expect(preloader.take()).toBe('blob:1')
    // Whoever took it releases it.
    expect(live.size).toBe(1)
    expect(preloader.source).toBeNull()
  })

  test('is skipped above the limit, and not at the limit', () => {
    const { preloader, requests } = setup()
    preloader.set(source(1, { bytes: MAX_PRELOAD_BYTES + 1 }))
    preloader.resume()
    expect(requests).toHaveLength(0)
    expect(preloader.take()).toBeNull()
    preloader.set(source(2, { bytes: MAX_PRELOAD_BYTES }))
    preloader.resume()
    expect(requests).toHaveLength(1)
  })

  test('is aborted when it is replaced, and its late answer makes no blob', async () => {
    const { preloader, requests, blobs } = setup()
    preloader.set(source(1))
    preloader.resume()
    preloader.set(source(2))
    expect(requests[0]!.signal.aborted).toBe(true)
    requests[0]!.answer(new Response('song'))
    await settled()
    await new Promise((resolve) => setTimeout(resolve, 5))
    expect(blobs).toHaveLength(0)
  })

  test('is released when it is replaced after it finished', async () => {
    const { preloader, requests, live } = setup()
    preloader.set(source(1))
    preloader.resume()
    requests[0]!.answer(new Response('song'))
    await vi.waitFor(() => expect(live.size).toBe(1))
    preloader.set(null)
    expect(live.size).toBe(0)
  })

  test('is kept when the same file is set again', async () => {
    const { preloader, requests, live } = setup()
    preloader.set(source(1))
    preloader.resume()
    preloader.set(source(1, { rowKey: 'other' }))
    expect(requests[0]!.signal.aborted).toBe(false)
    requests[0]!.answer(new Response('song'))
    await vi.waitFor(() => expect(live.size).toBe(1))
    preloader.set(source(1))
    preloader.resume()
    expect(requests).toHaveLength(1)
    expect(preloader.source?.rowKey).toBe('row1')
    expect(live.size).toBe(1)
  })

  test('is aborted when taken before it finished', () => {
    const { preloader, requests } = setup()
    preloader.set(source(1))
    preloader.resume()
    expect(preloader.take()).toBeNull()
    expect(requests[0]!.signal.aborted).toBe(true)
  })

  test('makes way when told to, and starts again later', () => {
    const { preloader, requests } = setup()
    preloader.set(source(1))
    preloader.resume()
    preloader.hold()
    expect(requests[0]!.signal.aborted).toBe(true)
    preloader.resume()
    expect(requests).toHaveLength(2)
  })

  test.each([
    ['the server refuses', (r: { answer: (x: Response) => void }) =>
      r.answer(new Response('song', { status: 404 }))],
    ['the size is wrong', (r: { answer: (x: Response) => void }) => r.answer(new Response('so'))],
  ])('gives up quietly when %s', async (_name, act) => {
    const { preloader, requests, blobs } = setup()
    preloader.set(source(1))
    preloader.resume()
    expect(preloader.pending).toBe(true)
    act(requests[0]!)
    await settled()
    await new Promise((resolve) => setTimeout(resolve, 5))
    expect(preloader.pending).toBe(false)
    preloader.resume()
    expect(requests).toHaveLength(1)
    expect(blobs).toHaveLength(0)
    expect(preloader.source?.trackId).toBe(1)
    expect(preloader.take()).toBeNull()
  })
})

describe('a download that breaks off', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  test.each([
    ['the network fails', (r: { fail: () => void }) => r.fail()],
    ['the server is busy', (r: { answer: (x: Response) => void }) =>
      r.answer(new Response('song', { status: 503 }))],
  ])('is made again after a rest when %s', async (_name, act) => {
    const { preloader, requests, live } = setup()
    preloader.set(source(1))
    preloader.resume()
    for (const [index, delay] of [1, 2, 4, 8, 15, 30, 30].entries()) {
      act(requests[index]!)
      await vi.advanceTimersByTimeAsync(delay * 1000 - 1)
      expect(preloader.pending).toBe(true)
      preloader.resume()
      expect(requests).toHaveLength(index + 1)
      await vi.advanceTimersByTimeAsync(1)
      preloader.resume()
      expect(requests).toHaveLength(index + 2)
    }
    requests.at(-1)!.answer(new Response('song'))
    await vi.waitFor(() => expect(live.size).toBe(1))
    expect(preloader.take()).toBe('blob:1')
  })

  test('is not waited for longer once the network is back', async () => {
    const { preloader, requests } = setup()
    preloader.set(source(1))
    preloader.resume()
    requests[0]!.fail()
    await settled()
    preloader.hurry()
    preloader.resume()
    expect(requests).toHaveLength(2)
  })

  test('leaves nothing behind for the track after it', async () => {
    const { preloader, requests } = setup()
    preloader.set(source(1))
    preloader.resume()
    requests[0]!.fail()
    await settled()
    preloader.set(source(2))
    preloader.resume()
    expect(requests.map((r) => r.url)).toEqual([source(1).url, source(2).url])
  })

  test('counts as broken off when nothing arrives for 15 seconds', async () => {
    const { preloader, requests } = setup()
    preloader.set(source(1))
    preloader.resume()
    await vi.advanceTimersByTimeAsync(14_999)
    expect(requests[0]!.signal.aborted).toBe(false)
    await vi.advanceTimersByTimeAsync(1)
    expect(requests[0]!.signal.aborted).toBe(true)
    await vi.advanceTimersByTimeAsync(1000)
    preloader.resume()
    expect(requests).toHaveLength(2)
  })

  test('may be slow, as long as something arrives', async () => {
    const { preloader, requests, live } = setup()
    preloader.set(source(1))
    preloader.resume()
    let send!: ReadableStreamDefaultController<Uint8Array>
    requests[0]!.answer(new Response(new ReadableStream<Uint8Array>({ start: (c) => void (send = c) })))
    for (const byte of [1, 2, 3, 4]) {
      await vi.advanceTimersByTimeAsync(10_000)
      send.enqueue(new Uint8Array([byte]))
    }
    send.close()
    await vi.waitFor(() => expect(live.size).toBe(1))
    expect(requests).toHaveLength(1)
  })
})
