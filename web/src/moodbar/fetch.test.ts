import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { loginNeeded } from '../api/client'
import {
  cachedColors,
  CACHE_LIMIT,
  requestMoodbar,
  resetMoodbars,
  ROW_GAP_MS,
  ROW_LIMIT,
  ROW_WAIT_MAX_MS,
  warmMoodbar,
  watchRowColors,
} from './fetch'
import { failed, fetchMock, paths, pending, ready } from './testMoodbar'

type Colors = Parameters<typeof watchRowColors>[2]
const row = () => vi.fn<Colors>()
/** Watch songs 1 to `count`, one row each. */
const screenOf = (count: number) =>
  Array.from({ length: count }, (_, index) => {
    const show = row()
    return { show, stop: watchRowColors(index + 1, 'normal', show) }
  })
const pass = (ms: number) => vi.advanceTimersByTimeAsync(ms)

function setPage(state: 'visible' | 'hidden') {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue(state)
  document.dispatchEvent(new Event('visibilitychange'))
}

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
  beforeEach(() => void vi.useFakeTimers())
  afterEach(() => {
    resetMoodbars()
    void vi.useRealTimers()
    vi.restoreAllMocks()
  })

  /** Every ask waits here until it is answered. */
  function held() {
    const answers: ((response: Response) => void)[] = []
    fetchMock.mockImplementation(() => new Promise((resolve) => answers.push(resolve)))
    return answers
  }

  test('ask a few at a time, at the lower priority', async () => {
    const answers = held()
    const rows = screenOf(5)
    expect(paths()).toEqual(['/api/moodbar/1?next=1', '/api/moodbar/2?next=1', '/api/moodbar/3?next=1'])
    expect(ROW_LIMIT).toBe(3)
    answers[0]!(ready())
    await pass(0)
    expect(rows[0]!.show).toHaveBeenCalledWith(expect.any(Array))
    expect(fetchMock).toHaveBeenCalledTimes(4)
    for (const answer of answers.slice(1)) answer(pending())
    await pass(0)
    expect(fetchMock).toHaveBeenCalledTimes(5)
  })

  test('that left the screen while waiting are not asked for', async () => {
    const answers = held()
    const rows = screenOf(4)
    rows[3]!.stop()
    for (const answer of answers) answer(ready())
    await pass(60_000)
    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(rows[3]!.show).not.toHaveBeenCalled()
  })

  test('ask again after Retry-After, then ever later, up to 30 seconds', async () => {
    expect(ROW_WAIT_MAX_MS).toBe(30_000)
    fetchMock.mockImplementation(() => Promise.resolve(pending('5')))
    screenOf(1)
    await pass(0)
    let asked = 1
    for (const wait of [5000, 10_000, 20_000, 30_000, 30_000]) {
      await pass(wait - 1)
      expect(fetchMock).toHaveBeenCalledTimes(asked)
      await pass(1)
      expect(fetchMock).toHaveBeenCalledTimes(++asked)
    }
  })

  test('stop once they have the colors', async () => {
    fetchMock.mockResolvedValueOnce(pending()).mockResolvedValueOnce(ready())
    const [first] = screenOf(1)
    await pass(120_000)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(first!.show).toHaveBeenCalledOnce()
    expect(vi.getTimerCount()).toBe(0)
  })

  test('stop once the server says that there is none', async () => {
    fetchMock.mockResolvedValueOnce(pending()).mockResolvedValueOnce(failed(404, 'no_moodbar'))
    const [first] = screenOf(1)
    await pass(120_000)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(first!.show).not.toHaveBeenCalled()
    expect(vi.getTimerCount()).toBe(0)
  })

  test('stop once they leave the screen, and leave nothing behind', async () => {
    const remove = vi.spyOn(document, 'removeEventListener')
    fetchMock.mockImplementation(() => Promise.resolve(pending()))
    const [first] = screenOf(1)
    await pass(0)
    first!.stop()
    expect(vi.getTimerCount()).toBe(0)
    expect(remove).toHaveBeenCalledWith('visibilitychange', expect.any(Function))
    await pass(120_000)
    expect(fetchMock).toHaveBeenCalledOnce()
  })

  test('that leave during an ask are not asked for again', async () => {
    const answers = held()
    const [first] = screenOf(1)
    first!.stop()
    answers[0]!(pending())
    await pass(120_000)
    expect(fetchMock).toHaveBeenCalledOnce()
    expect(vi.getTimerCount()).toBe(0)
  })

  test('stop while the page is hidden, and go on when it is back', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(pending()))
    screenOf(1)
    await pass(0)
    setPage('hidden')
    await pass(120_000)
    expect(fetchMock).toHaveBeenCalledOnce()
    setPage('visible')
    await pass(0)
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  test('that come up while the page is hidden wait with their first ask', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(ready()))
    setPage('hidden')
    screenOf(1)
    await pass(120_000)
    expect(fetchMock).not.toHaveBeenCalled()
    setPage('visible')
    expect(fetchMock).toHaveBeenCalledOnce()
  })

  test('take a failed ask like a pending one', async () => {
    fetchMock
      .mockRejectedValueOnce(new Error('down'))
      .mockResolvedValueOnce(failed(503, 'unavailable'))
      .mockResolvedValueOnce(ready())
    const [first] = screenOf(1)
    await pass(2999)
    expect(fetchMock).toHaveBeenCalledOnce()
    await pass(1)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    await pass(6000)
    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(first!.show).toHaveBeenCalledOnce()
  })

  test('that fail free their turn', async () => {
    fetchMock.mockRejectedValue(new Error('down'))
    screenOf(4)
    await pass(0)
    expect(fetchMock).toHaveBeenCalledTimes(4)
  })

  test('share one request for the same track', async () => {
    fetchMock.mockResolvedValueOnce(pending()).mockResolvedValueOnce(ready())
    const shows = [row(), row()]
    for (const show of shows) watchRowColors(1, 'normal', show)
    expect(fetchMock).toHaveBeenCalledOnce()
    await pass(3000)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    for (const show of shows) expect(show).toHaveBeenCalledOnce()
  })

  test('show what the seek bar or the warming got, without a request', async () => {
    fetchMock.mockResolvedValueOnce(pending()).mockResolvedValueOnce(ready())
    const [first] = screenOf(1)
    await pass(0)
    await warmMoodbar(1, 'normal')
    expect(first!.show).toHaveBeenCalledOnce()
    await pass(120_000)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(vi.getTimerCount()).toBe(0)
  })

  test('a screen of 30 that wait makes no burst', async () => {
    const times: number[] = []
    fetchMock.mockImplementation(() => {
      times.push(performance.now())
      return Promise.resolve(pending())
    })
    const start = performance.now()
    screenOf(30)
    await pass(60_000)
    // The first ask of each, and then four more in the first minute.
    expect(times).toHaveLength(150)
    expect(ROW_GAP_MS).toBe(250)
    const repeats = times.slice(30).map((time) => time - start)
    for (let at = 1; at < repeats.length; at++) {
      expect(repeats[at]! - repeats[at - 1]!).toBeGreaterThanOrEqual(ROW_GAP_MS)
    }
    expect(vi.getTimerCount()).toBe(1)
  })

  test('take turns when there are a round of them takes long', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(pending()))
    screenOf(200)
    await pass(120_000)
    const asks = new Map<string, number>()
    for (const path of paths()) asks.set(path, (asks.get(path) ?? 0) + 1)
    expect(asks.size).toBe(200)
    expect(Math.min(...asks.values())).toBeGreaterThanOrEqual(3)
  })

  test('keep the pace when a hidden page comes back', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(pending()))
    screenOf(30)
    await pass(0)
    setPage('hidden')
    await pass(120_000)
    setPage('visible')
    await pass(0)
    expect(fetchMock).toHaveBeenCalledTimes(31)
    await pass(1000)
    expect(fetchMock).toHaveBeenCalledTimes(35)
  })
})
