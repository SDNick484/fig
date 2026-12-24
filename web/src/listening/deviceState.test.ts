import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { DeviceState } from './deviceState'
import type { RequestInit, Store } from './outbox'
import { fakePage, fakeStore, timers } from './testing'

interface Saved {
  rows: number[]
  note?: string
}

let store: ReturnType<typeof fakeStore>
let page: ReturnType<typeof fakePage>
let calls: (RequestInit & { path: string; atMs: number })[]
let server: (init: RequestInit) => Promise<unknown>
let made: DeviceState<Saved>[]

const empty = (): Saved => ({ rows: [] })
const validate = (value: unknown): Saved | null =>
  typeof value === 'object' && value !== null && Array.isArray((value as Saved).rows)
    ? (value as Saved)
    : null
const fail = (status?: number) => () =>
  Promise.reject(Object.assign(new Error('refused'), status === undefined ? {} : { status }))
const ok = () => Promise.resolve(undefined)
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms)
const settle = () => wait(0)

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(1_000_000_000)
  store = fakeStore()
  page = fakePage()
  calls = []
  server = ok
  made = []
})

afterEach(() => {
  for (const state of made) state.dispose()
  vi.useRealTimers()
})

function deviceState(storage: Store | null = store): DeviceState<Saved> {
  const state = new DeviceState<Saved>({
    storage,
    timers,
    page,
    validate,
    empty,
    now: () => Date.now(),
    request: (path, init) => {
      calls.push({ ...init, path, atMs: Date.now() - 1_000_000_000 })
      return server(init)
    },
  })
  made.push(state)
  return state
}

const puts = () => calls.filter((call) => call.method === 'PUT')
const sentRows = () => puts().map((c) => (c.body as { state: { data: Saved } }).state.data.rows)

test('what the server would refuse goes there smaller, and stays whole in storage', async () => {
  const smaller = vi.fn((state: Saved) => (state.note ? { rows: state.rows } : null))
  const state = new DeviceState<Saved>({
    storage: store, timers, page, validate, empty, smaller,
    now: () => Date.now(),
    request: (path, init) => {
      calls.push({ ...init, path, atMs: 0 })
      return server(init)
    },
  })
  made.push(state)
  const limit = 1024 * 1024
  // Two bytes each, so that the characters alone would fit.
  const note = 'é'.repeat(limit / 2)
  state.save(1, { rows: [1], note: note.slice(100) })
  await settle()
  expect(puts()[0]!.body).toMatchObject({ state: { data: { rows: [1], note: note.slice(100) } } })
  expect(smaller).not.toHaveBeenCalled()
  state.save(2, { rows: [2], note })
  await settle()
  expect(puts()[1]!.body).toEqual({ state: { savedAt: 1_000_000, data: { rows: [2] } } })
  expect(JSON.parse(store.getItem('fig.state.2')!)).toMatchObject({ data: { note } })
})

test('saves in browser storage at once, and on the server with the time', async () => {
  deviceState().save(2, { rows: [1] })
  expect(JSON.parse(store.getItem('fig.state.2') ?? '')).toEqual({
    savedAt: 1_000_000,
    data: { rows: [1] },
  })
  await settle()
  expect(calls).toMatchObject([
    {
      path: '/api/device/state',
      method: 'PUT',
      profileId: 2,
      keepalive: false,
      body: { state: { savedAt: 1_000_000, data: { rows: [1] } } },
    },
  ])
})

test('saves on the server at most every 10 seconds, ending with the latest', async () => {
  const state = deviceState()
  for (let i = 0; i < 25; i++) {
    state.save(2, { rows: [i] })
    await wait(1000)
  }
  await wait(60_000)
  expect(puts().map((c) => c.atMs)).toEqual([0, 10_000, 20_000, 30_000])
  expect(sentRows()).toEqual([[0], [9], [19], [24]])
})

test('each profile has its own copy', async () => {
  const state = deviceState()
  state.save(1, { rows: [1] })
  state.save(2, { rows: [2] })
  await settle()
  expect(puts().map((c) => c.profileId)).toEqual([1, 2])
  expect(await state.load(1)).toEqual({ rows: [1] })
  expect(await state.load(2)).toEqual({ rows: [2] })
})

test('loading prefers browser storage, without asking the server', async () => {
  store.setItem('fig.state.2', JSON.stringify({ savedAt: 1, data: { rows: [5] } }))
  server = () => Promise.resolve({ state: { savedAt: 999, data: { rows: [6] } } })
  expect(await deviceState().load(2)).toEqual({ rows: [5] })
  expect(calls).toEqual([])
})

test.each([
  ['missing', null],
  ['not JSON', '{'],
  ['the wrong shape', '{"savedAt":1,"data":{"rows":"no"}}'],
  ['not an envelope', '7'],
])('loading falls back to the server when the browser copy is %s', async (_name, raw) => {
  if (raw !== null) store.setItem('fig.state.2', raw)
  server = () => Promise.resolve({ state: { savedAt: 9, data: { rows: [6] } } })
  expect(await deviceState().load(2)).toEqual({ rows: [6] })
  expect(calls).toMatchObject([{ path: '/api/device/state', method: 'GET', profileId: 2 }])
})

test.each([
  ['has nothing', () => Promise.resolve({ state: null })],
  ['is damaged', () => Promise.resolve({ state: { data: 3 } })],
  ['answers nonsense', () => Promise.resolve('<html>')],
  ['fails', fail(500)],
])('damaged state gives an empty playlist when the server %s', async (_name, answer) => {
  store.setItem('fig.state.2', '{')
  server = answer
  expect(await deviceState().load(2)).toEqual({ rows: [] })
})

test('a save made while the server was answering wins', async () => {
  const state = deviceState()
  let finish: (value: unknown) => void = () => {}
  server = (init) => (init.method === 'GET' ? new Promise((done) => (finish = done)) : ok())
  const loading = state.load(2)
  state.save(2, { rows: [8] })
  finish({ state: { savedAt: 1, data: { rows: [1] } } })
  expect(await loading).toEqual({ rows: [8] })
})

test('a failed save is tried again after 10 seconds', async () => {
  server = fail()
  deviceState().save(2, { rows: [1] })
  await wait(9999)
  expect(puts()).toHaveLength(1)
  server = ok
  await wait(1)
  expect(puts()).toHaveLength(2)
  await wait(60_000)
  expect(puts()).toHaveLength(2)
})

test.each([400, 413])('a save refused with %i is not repeated', async (status) => {
  server = fail(status)
  deviceState().save(2, { rows: [1] })
  await wait(60_000)
  expect(puts()).toHaveLength(1)
})

test('one save is on its way at a time', async () => {
  let finish: (value: unknown) => void = () => {}
  server = () => new Promise((done) => (finish = done))
  const state = deviceState()
  state.save(2, { rows: [1] })
  await settle()
  state.save(2, { rows: [2] })
  await wait(60_000)
  expect(puts()).toHaveLength(1)
  server = ok
  finish(undefined)
  await settle()
  expect(sentRows()).toEqual([[1], [2]])
})

test.each([
  ['pagehide', () => page.window.dispatchEvent(new Event('pagehide'))],
  ['hidden', () => page.setVisibility('hidden')],
])('on %s saves at once with a keepalive request, once', async (_name, leave) => {
  const state = deviceState()
  state.save(2, { rows: [1] })
  await settle()
  state.save(2, { rows: [2] })
  server = () => new Promise(() => {})
  leave()
  leave()
  expect(puts().map((c) => c.keepalive)).toEqual([false, true])
  expect(sentRows()).toEqual([[1], [2]])
})

test('nothing is sent on leaving when the server has the latest', async () => {
  deviceState().save(2, { rows: [1] })
  await settle()
  page.window.dispatchEvent(new Event('pagehide'))
  expect(puts()).toHaveLength(1)
})

test('a save made while the page is closing goes at once', async () => {
  const state = deviceState()
  state.save(2, { rows: [1] })
  await settle()
  page.window.dispatchEvent(new Event('pagehide'))
  state.save(2, { rows: [2] })
  expect(puts().map((c) => c.keepalive)).toEqual([false, true])
  await settle()
  page.window.dispatchEvent(new Event('pageshow'))
  state.save(2, { rows: [3] })
  expect(puts()).toHaveLength(2)
})

test('a body over 64 KB is sent without keepalive, counting bytes', async () => {
  const state = deviceState()
  state.save(2, { rows: [1] })
  await settle()
  state.save(2, { rows: [2], note: 'é'.repeat(33_000) })
  page.window.dispatchEvent(new Event('pagehide'))
  expect(puts().map((c) => c.keepalive)).toEqual([false, false])
})

test('the 64 KB limit is shared by the requests sent together', async () => {
  const state = deviceState()
  server = fail()
  state.save(1, { rows: [1], note: 'x'.repeat(40_000) })
  state.save(2, { rows: [2], note: 'x'.repeat(40_000) })
  await settle()
  server = ok
  page.window.dispatchEvent(new Event('pagehide'))
  expect(puts().slice(2).map((c) => c.keepalive)).toEqual([true, false])
})

test.each(['getItem', 'setItem', 'both'] as const)(
  'storage whose %s throws: works in memory',
  async (broken) => {
    store.broken = broken
    const state = deviceState()
    state.save(2, { rows: [4] })
    expect(await state.load(2)).toEqual({ rows: [4] })
  },
)

test('a full storage does not leave an older copy behind', async () => {
  const state = deviceState()
  state.save(2, { rows: [1] })
  store.broken = 'setItem'
  state.save(2, { rows: [2] })
  expect(await state.load(2)).toEqual({ rows: [2] })
  expect(store.getItem('fig.state.2')).toBeNull()
})

test('no storage at all', async () => {
  const state = deviceState(null)
  state.save(2, { rows: [4] })
  expect(await state.load(2)).toEqual({ rows: [4] })
})

test('what is saved is a copy', async () => {
  const rows = [1]
  const state = deviceState(null)
  state.save(2, { rows })
  rows.push(2)
  expect(await state.load(2)).toEqual({ rows: [1] })
})

test('dispose stops the timer and the listeners', async () => {
  const state = deviceState()
  state.save(2, { rows: [1] })
  await settle()
  state.save(2, { rows: [2] })
  state.dispose()
  page.window.dispatchEvent(new Event('pagehide'))
  await wait(60_000)
  expect(puts()).toHaveLength(1)
})
