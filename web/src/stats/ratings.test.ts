import { beforeEach, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import { deferred, json, mockFetch, stats, track } from '../context/music/testData'
import * as toast from '../ui/Toast'
import { latestStats, noteStats, setRating, statsMark, statsOf } from './ratings'

const song = track(1, { stats: stats({ rating: 4, playCount: 3 }) })
const flush = () => new Promise((done) => setTimeout(done))

beforeEach(() => {
  profileId.value = null
  profileId.value = 1
  vi.restoreAllMocks()
})

test('shows the rating at once, and keeps the server answer', async () => {
  const answer = deferred()
  const fetch = mockFetch({ '/api/tracks/1/rating': () => answer.promise })
  void setRating(1, 9)
  expect(statsOf(song)).toMatchObject({ rating: 9, playCount: 3 })
  expect(fetch.mock.calls[0]![1]).toMatchObject({ method: 'PUT', body: '{"rating":9}' })
  answer.resolve(stats({ rating: 9, playCount: 4 }))
  await flush()
  expect(latestStats.value.get(1)).toMatchObject({ rating: 9, playCount: 4 })
})

test('goes back, with a message, when the server refuses', async () => {
  const shown = vi.spyOn(toast, 'showToast')
  mockFetch({
    '/api/tracks/1/rating': () => json({ error: { code: 'x', message: 'Not today' } }, 500),
  })
  await setRating(1, 9)
  expect(statsOf(song).rating).toBe(4)
  expect(shown).toHaveBeenCalledWith('The rating was not saved. Not today')
})

test('sends one rating at a time, so the last choice wins', async () => {
  const first = deferred()
  const fetch = mockFetch({
    '/api/tracks/1/rating': (_url: string, init: RequestInit) =>
      init.body === '{"rating":2}' ? first.promise : json(stats({ rating: null })),
  })
  void setRating(1, 2)
  void setRating(1, 6)
  const last = setRating(1, null)
  expect(statsOf(song).rating).toBeNull()
  expect(fetch).toHaveBeenCalledTimes(1)
  first.resolve(stats({ rating: 2 }))
  await last
  // The middle choice was already out of date when its turn came.
  expect(fetch.mock.calls.map((call) => call[1]!.body)).toEqual(['{"rating":2}', '{"rating":null}'])
  expect(statsOf(song).rating).toBeNull()
})

test('forgets everything, and drops late answers, when the profile changes', async () => {
  const answer = deferred()
  const fetch = mockFetch({ '/api/tracks/1/rating': () => answer.promise })
  const sent = setRating(1, 9)
  const queued = setRating(1, 10)
  profileId.value = 2
  expect(statsOf(song).rating).toBe(4)
  answer.resolve(stats({ rating: 9 }))
  await Promise.all([sent, queued])
  expect(latestStats.value.size).toBe(0)
  expect(fetch).toHaveBeenCalledTimes(1) // Never sent under the other profile.
})

test('an answer that was asked for before a newer one does not replace it', () => {
  const older = statsMark()
  const newer = statsMark()
  noteStats([track(1, { stats: stats({ playCount: 8 }) })], newer)
  noteStats([track(1, { stats: stats({ playCount: 7 }) })], older)
  expect(statsOf(song).playCount).toBe(8)
})
