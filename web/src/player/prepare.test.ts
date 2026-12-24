import { expect, test, vi } from 'vitest'
import { ApiError } from '../api/client'
import { prepare, type PrepareOptions } from './prepare'

const body = { playable: ['mp3'], quality: 'auto', next: true } as const
const ready = { status: 'ready', url: '/api/stream/7/original', mime: 'audio/mpeg', bytes: 10 }

/** Gives the answers in turn, and throws those that are errors. */
function run(answers: unknown[], options: Partial<PrepareOptions> = {}) {
  const request = vi.fn(() => {
    const answer = answers.length > 1 ? answers.shift() : answers[0]
    return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer)
  })
  const waits: number[] = []
  const wait = (ms: number) => {
    waits.push(ms)
    return Promise.resolve()
  }
  const result = prepare(7, { ...body, playable: [...body.playable] }, {
    request, profileId: 2, wait, wanted: () => true, ...options,
  })
  return { request, waits, result }
}

test('sends the contract, for the profile it was made for', async () => {
  const { request, result } = run([ready])
  await expect(result).resolves.toEqual({
    kind: 'ready',
    source: { trackId: 7, url: '/api/stream/7/original', mime: 'audio/mpeg', bytes: 10 },
  })
  expect(request).toHaveBeenCalledExactlyOnceWith('/api/stream/7/prepare', {
    method: 'POST', body, profileId: 2,
  })
})

test('asks again after the time the server names, until it is ready', async () => {
  const pending = { status: 'pending', retryAfterMs: 700 }
  const { waits, result } = run([pending, { status: 'pending' }, ready])
  expect((await result).kind).toBe('ready')
  expect(waits).toEqual([700, 500])
})

test.each([
  ['missing', new ApiError('not_found', 404, 'Gone')],
  ['login', new ApiError('login_needed', 401, 'Sign in again')],
  ['login', new ApiError('login_needed', 0, 'Sign in again')],
  ['failed', new ApiError('bad_request', 400, 'No')],
  ['failed', { status: 'failed', message: 'ffmpeg stopped' }],
  ['failed', { status: 'ready' }],
  ['failed', undefined],
])('%s, without asking twice', async (kind, answer) => {
  const { request, result } = run([answer])
  expect((await result).kind).toBe(kind)
  expect(request).toHaveBeenCalledOnce()
})

test.each([0, 429, 500, 503])('status %i is tried again for 30 seconds', async (status) => {
  const onTrouble = vi.fn()
  const { waits, result } = run([new ApiError('busy', status, 'Busy')], { onTrouble })
  await expect(result).resolves.toEqual({ kind: 'unavailable', message: 'Busy' })
  expect(waits).toEqual([1000, 2000, 4000, 8000, 15_000])
  expect(onTrouble).toHaveBeenCalledTimes(5)
})

test('stops as soon as nobody wants it', async () => {
  const { request, result } = run([{ status: 'pending' }], { wanted: () => request.mock.calls.length < 2 })
  expect((await result).kind).toBe('unwanted')
  expect(request).toHaveBeenCalledTimes(2)
})
