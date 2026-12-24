import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { loginNeeded } from '../api/client'
import {
  cachedColors,
  CACHE_LIMIT,
  loadRowColors,
  requestMoodbar,
  resetMoodbars,
  ROW_LIMIT,
  warmMoodbar,
} from './fetch'
import { failed, fetchMock, paths, pending, ready } from './testMoodbar'

const wanted = () => true

beforeEach(() => {
  resetMoodbars()
  loginNeeded.value = false
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  fetchMock.mockReset()
  vi.unstubAllGlobals()
})

describe('one request', () => {
  test('gives the bytes, and asks for the next track with next=1', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(ready(1, 2, 3)))
    await expect(requestMoodbar(7)).resolves.toEqual({ kind: 'ready', data: new Uint8Array([1, 2, 3]) })
    await requestMoodbar(8, true)
    expect(paths()).toEqual(['/api/moodbar/7', '/api/moodbar/8?next=1'])
  })

  test('reads how long to wait from a 202', async () => {
    fetchMock.mockResolvedValueOnce(pending('5')).mockResolvedValueOnce(pending(''))
    await expect(requestMoodbar(1)).resolves.toEqual({ kind: 'pending', retryAfterMs: 5000 })
    await expect(requestMoodbar(1)).resolves.toEqual({ kind: 'pending', retryAfterMs: 3000 })
  })

  test('takes a 404 as never', async () => {
    fetchMock.mockResolvedValue(failed(404, 'not_found'))
    await expect(requestMoodbar(1)).resolves.toEqual({ kind: 'never' })
  })

  test('takes an empty answer as never', async () => {
    fetchMock.mockResolvedValue(new Response(new Uint8Array(0)))
    await expect(requestMoodbar(1)).resolves.toEqual({ kind: 'never' })
  })

  test('asks for a login like any other call', async () => {
    fetchMock.mockResolvedValue(failed(401, 'login_needed'))
    await expect(requestMoodbar(1)).rejects.toMatchObject({ status: 401 })
    expect(loginNeeded.value).toBe(true)
    const headers = new Headers(fetchMock.mock.calls[0]![1]?.headers)
    expect(headers.get('X-Requested-With')).toBe('XMLHttpRequest')
  })
})

describe('warming the next track', () => {
  test('caches its colors at the lower priority', async () => {
    fetchMock.mockResolvedValue(ready())
    await warmMoodbar(4, 'normal')
    expect(paths()).toEqual(['/api/moodbar/4?next=1'])
    expect(cachedColors(4, 'normal')).toHaveLength(2)
    expect(cachedColors(4, 'angry')).toBeUndefined()
    await warmMoodbar(4, 'normal')
    expect(fetchMock).toHaveBeenCalledOnce()
  })

  test('does not poll, and keeps quiet about errors', async () => {
    fetchMock.mockResolvedValueOnce(pending()).mockRejectedValueOnce(new Error('down'))
    await warmMoodbar(4, 'normal')
    await warmMoodbar(4, 'normal')
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(cachedColors(4, 'normal')).toBeUndefined()
  })
})

test('the cache holds 200 tracks, and the oldest goes first', async () => {
  expect(CACHE_LIMIT).toBe(200)
  fetchMock.mockImplementation(() => Promise.resolve(ready()))
  for (let id = 1; id <= CACHE_LIMIT; id++) await warmMoodbar(id, 'normal')
  expect(cachedColors(1, 'normal')).toBeDefined() // used now, so 2 is the oldest
  await warmMoodbar(CACHE_LIMIT + 1, 'normal')
  expect(cachedColors(2, 'normal')).toBeUndefined()
  expect(cachedColors(1, 'normal')).toBeDefined()
  expect(cachedColors(CACHE_LIMIT + 1, 'normal')).toBeDefined()
})

describe('rows', () => {
  test('ask a few at a time, at the lower priority', async () => {
    const answers: ((response: Response) => void)[] = []
    fetchMock.mockImplementation(() => new Promise((resolve) => answers.push(resolve)))
    const rows = [1, 2, 3, 4, 5].map((id) => loadRowColors(id, 'normal', wanted))
    expect(paths()).toEqual(['/api/moodbar/1?next=1', '/api/moodbar/2?next=1', '/api/moodbar/3?next=1'])
    expect(ROW_LIMIT).toBe(3)
    answers[0]!(ready())
    await expect(rows[0]).resolves.toHaveLength(2)
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4))
    for (const answer of answers.slice(1)) answer(pending())
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(5))
    answers[4]!(ready())
    await expect(Promise.all(rows.slice(1, 4))).resolves.toEqual([null, null, null])
    await expect(rows[4]).resolves.toHaveLength(2)
  })

  test('that left the screen while waiting are not asked for', async () => {
    const answers: ((response: Response) => void)[] = []
    fetchMock.mockImplementation(() => new Promise((resolve) => answers.push(resolve)))
    let onScreen = true
    const rows = [1, 2, 3].map((id) => loadRowColors(id, 'normal', wanted))
    const gone = loadRowColors(4, 'normal', () => onScreen)
    onScreen = false
    for (const answer of answers) answer(ready())
    await Promise.all(rows)
    await expect(gone).resolves.toBeNull()
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })

  test('show nothing for an error, and free their turn', async () => {
    fetchMock.mockRejectedValue(new Error('down'))
    await expect(
      Promise.all([1, 2, 3, 4].map((id) => loadRowColors(id, 'normal', wanted))),
    ).resolves.toEqual([null, null, null, null])
  })

  test('share one request for the same track', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(ready()))
    await Promise.all([loadRowColors(1, 'normal', wanted), loadRowColors(1, 'normal', wanted)])
    expect(fetchMock).toHaveBeenCalledOnce()
  })
})
