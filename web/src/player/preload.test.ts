import { describe, expect, test, vi } from 'vitest'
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
      }),
    createObjectURL: (blob) => {
      blobs.push(blob)
      const url = `blob:${blobs.length}`
      live.add(url)
      return url
    },
    revokeObjectURL: (url) => void live.delete(url),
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
    ['the network fails', (r: { fail: () => void }) => r.fail()],
    ['the server refuses', (r: { answer: (x: Response) => void }) =>
      r.answer(new Response('song', { status: 500 }))],
    ['the size is wrong', (r: { answer: (x: Response) => void }) => r.answer(new Response('so'))],
  ])('gives up quietly when %s', async (_name, act) => {
    const { preloader, requests, blobs } = setup()
    preloader.set(source(1))
    preloader.resume()
    act(requests[0]!)
    await settled()
    await new Promise((resolve) => setTimeout(resolve, 5))
    preloader.resume()
    expect(requests).toHaveLength(1)
    expect(blobs).toHaveLength(0)
    expect(preloader.source?.trackId).toBe(1)
    expect(preloader.take()).toBeNull()
  })
})
