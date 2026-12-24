import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Track } from '../api/types'
import { track } from '../playlist/fixtures'
import { settled } from './fakeAudio'
import { createTrackCache } from './tracks'

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))
beforeEach(() => void vi.useFakeTimers())
afterEach(() => void vi.useRealTimers())

const range = (count: number) => Array.from({ length: count }, (_, i) => i + 1)

test('fetches 500 at a time, the first ones first, and each track once', async () => {
  const fetch = vi.fn((ids: number[]) => Promise.resolve(ids.map((id) => track(id))))
  const cache = createTrackCache({ fetch, wait })
  cache.want([1100, ...range(1200), 3, 3])
  cache.want([5])
  await settled()
  expect(fetch.mock.calls.map(([ids]) => ids.length)).toEqual([500, 500, 200])
  expect(fetch.mock.calls[0]![0].slice(0, 3)).toEqual([1100, 1, 2])
  expect(cache.all.value.size).toBe(1200)
  cache.want(range(1200))
  await settled()
  expect(fetch).toHaveBeenCalledTimes(3)
})

test('a track the server does not know is missing', async () => {
  const cache = createTrackCache({ fetch: () => Promise.resolve([track(1)]), wait })
  cache.want([1, 2])
  await settled()
  expect(cache.get(1)?.missing).toBe(false)
  expect(cache.get(2)?.missing).toBe(true)
  expect(cache.get(3)).toBeUndefined()
})

test('a failed request is made again, later', async () => {
  const fetch = vi.fn((ids: number[]) => Promise.resolve(ids.map((id) => track(id))))
  fetch.mockRejectedValueOnce(new Error('no network'))
  const cache = createTrackCache({ fetch, wait })
  cache.want([1])
  await settled()
  expect(cache.get(1)).toBeUndefined()
  await vi.advanceTimersByTimeAsync(2000)
  expect(cache.get(1)?.title).toBe('Song 1')
})

test('an answer for the profile before is dropped', async () => {
  const answers: ((tracks: Track[]) => void)[] = []
  const cache = createTrackCache({ fetch: () => new Promise((done) => answers.push(done)), wait })
  cache.want([1])
  cache.forget()
  cache.want([1])
  answers[0]!([track(1, { title: 'Old' })])
  await settled()
  expect(cache.get(1)).toBeUndefined()
  answers[1]!([track(1, { title: 'New' })])
  await settled()
  expect(cache.get(1)?.title).toBe('New')
})

test('a file that is gone stays missing until it is found, whatever the list says', async () => {
  const cache = createTrackCache({ fetch: (ids) => Promise.resolve(ids.map((id) => track(id))), wait })
  cache.markMissing(1)
  expect(cache.get(1)?.missing).toBe(true)
  await settled()
  expect(cache.get(1)).toMatchObject({ missing: true, title: 'Song 1' })
  cache.markFound(1)
  await settled()
  expect(cache.get(1)?.missing).toBe(false)
})
