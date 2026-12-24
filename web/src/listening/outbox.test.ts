import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import type { PlayEvent } from '../api/types'
import { Outbox, type RequestInit, type Store } from './outbox'
import { fakePage, fakeStore, timers } from './testing'

interface Sent {
  ids: string[]
  profileId: number
}

let store: ReturnType<typeof fakeStore>
let page: ReturnType<typeof fakePage>
let sent: Sent[]
/** What the next requests do: a status to fail with, or a list of accepted ids. */
let answer: (ids: string[]) => Promise<unknown>
let boxes: Outbox[]

const accept = (ids: string[]) => Promise.resolve({ accepted: ids })
const fail = (status?: number) => () =>
  Promise.reject(Object.assign(new Error('refused'), status === undefined ? {} : { status }))

beforeEach(() => {
  vi.useFakeTimers()
  store = fakeStore()
  page = fakePage()
  sent = []
  answer = accept
  boxes = []
})

afterEach(() => {
  for (const box of boxes) box.dispose()
  vi.useRealTimers()
})

function outbox(storage: Store | null = store): Outbox {
  const box = new Outbox({
    storage,
    timers,
    page,
    request: (path: string, init: RequestInit) => {
      expect(path).toBe('/api/events')
      expect(init.method).toBe('POST')
      const ids = (init.body as { events: PlayEvent[] }).events.map((e) => e.id)
      sent.push({ ids, profileId: init.profileId })
      return answer(ids)
    },
  })
  boxes.push(box)
  return box
}

const event = (id: string): PlayEvent => ({ id, trackId: 1, kind: 'play', fraction: 1, at: 100 })
const settle = () => vi.advanceTimersByTimeAsync(0)
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms)
const stored = (): string[] =>
  (JSON.parse(store.getItem('fig.outbox') ?? '[]') as { event: PlayEvent }[]).map((e) => e.event.id)

test('sends an added event as it is, and removes it once accepted', async () => {
  const bodies: unknown[] = []
  const box = new Outbox({
    storage: store,
    timers,
    page,
    request: (_path, init) => {
      bodies.push(init.body)
      return accept(['a'])
    },
  })
  boxes.push(box)
  box.add(event('a'), 3)
  await settle()
  expect(bodies).toEqual([{ events: [event('a')] }])
  expect(stored()).toEqual([])
})

test('sends events stored before startedAt existed, as they were stored', async () => {
  const old: PlayEvent = { id: 'old', trackId: 1, kind: 'play', fraction: 1, at: 100 }
  store.setItem('fig.outbox', JSON.stringify([{ profileId: 3, event: old }]))
  const bodies: unknown[] = []
  const box = new Outbox({
    storage: store,
    timers,
    page,
    request: (_path, init) => {
      bodies.push(init.body)
      return accept(['old', 'new'])
    },
  })
  boxes.push(box)
  box.add({ ...event('new'), startedAt: 90 }, 3)
  await settle()
  expect(bodies).toEqual([{ events: [old, { ...event('new'), startedAt: 90 }] }])
  expect(Object.keys((bodies[0] as { events: PlayEvent[] }).events[0]!)).not.toContain('startedAt')
  expect(stored()).toEqual([])
})

test('survives a reload', async () => {
  answer = fail()
  outbox().add(event('a'), 3)
  await settle()
  boxes[0]?.dispose()
  answer = accept
  sent = []
  outbox()
  await settle()
  expect(sent).toEqual([{ ids: ['a'], profileId: 3 }])
  expect(stored()).toEqual([])
})

test('sends batches of 50, and events keep the profile that made them', async () => {
  answer = fail()
  const box = outbox()
  for (let i = 0; i < 60; i++) box.add(event(`a${i}`), 1)
  box.add(event('b'), 2)
  await settle()
  answer = accept
  sent = []
  await wait(5000)
  await wait(100)
  expect(sent.map((s) => [s.ids.length, s.profileId])).toEqual([
    [50, 1],
    [10, 1],
    [1, 2],
  ])
})

test('drops only the accepted ids', async () => {
  const box = outbox()
  answer = () => Promise.resolve({ accepted: ['a'] })
  box.add(event('a'), 1)
  box.add(event('b'), 1)
  await settle()
  expect(stored()).toEqual(['b'])
})

test('delays grow to 5 minutes, and an added event does not cut them short', async () => {
  answer = fail()
  const box = outbox()
  box.add(event('a'), 1)
  await settle()
  for (const delay of [5, 10, 20, 40, 80, 160, 300, 300]) {
    const before = sent.length
    box.add(event(`at-${before}`), 1)
    await wait(delay * 1000 - 1)
    expect(sent.length).toBe(before)
    await wait(1)
    expect(sent.length).toBe(before + 1)
  }
})

test('sends at once when the page becomes visible, and not when it is hidden', async () => {
  answer = fail()
  outbox().add(event('a'), 1)
  await settle()
  await wait(5000)
  sent = []
  page.setVisibility('hidden')
  await settle()
  expect(sent).toEqual([])
  answer = accept
  page.setVisibility('visible')
  await settle()
  expect(sent).toHaveLength(1)
  expect(stored()).toEqual([])
})

test('sends one request at a time', async () => {
  let finish = () => {}
  answer = (ids) => new Promise((done) => (finish = () => done({ accepted: ids })))
  const box = outbox()
  box.add(event('a'), 1)
  await settle()
  box.add(event('b'), 1)
  page.setVisibility('visible')
  await wait(600_000)
  expect(sent).toHaveLength(1)
  answer = accept
  finish()
  await settle()
  expect(sent.map((s) => s.ids)).toEqual([['a'], ['b']])
})

test.each([401, 403, 500, 503, undefined])('keeps everything on %s', async (status) => {
  answer = fail(status)
  const box = outbox()
  box.add(event('a'), 1)
  box.add(event('b'), 1)
  await settle()
  expect(stored()).toEqual(['a', 'b'])
  expect(sent).toHaveLength(1)
})

test('keeps everything when the answer is not what was expected', async () => {
  answer = () => Promise.resolve('<html>')
  outbox().add(event('a'), 1)
  await settle()
  expect(stored()).toEqual(['a'])
  expect(sent).toHaveLength(1)
})

test('after a 400 sends one at a time and drops only the refused', async () => {
  answer = (ids) => (ids.includes('bad') ? fail(400)() : accept(ids))
  const box = outbox()
  for (const id of ['a', 'bad', 'c']) box.add(event(id), 1)
  await settle()
  expect(sent.map((s) => s.ids)).toEqual([['a', 'bad', 'c'], ['a'], ['bad'], ['c']])
  expect(stored()).toEqual([])
})

test('a failure while sending one at a time keeps the rest', async () => {
  answer = (ids) => (ids.length > 1 ? fail(400)() : ids[0] === 'a' ? accept(ids) : fail(500)())
  const box = outbox()
  for (const id of ['a', 'b', 'c']) box.add(event(id), 1)
  await settle()
  expect(sent.map((s) => s.ids)).toEqual([['a', 'b', 'c'], ['a'], ['b']])
  expect(stored()).toEqual(['b', 'c'])
})

test('holds 5000 events, dropping the oldest', async () => {
  answer = fail()
  const old = Array.from({ length: 5000 }, (_, i) => ({ profileId: 1, event: event(`e${i}`) }))
  store.setItem('fig.outbox', JSON.stringify(old))
  outbox().add(event('new'), 1)
  await settle()
  expect(stored()).toHaveLength(5000)
  expect(stored()[0]).toBe('e1')
  expect(stored()[4999]).toBe('new')
})

describe('two tabs', () => {
  test('do not lose each other’s events', async () => {
    let finish = () => {}
    answer = (ids) => new Promise((done) => (finish = () => done({ accepted: ids })))
    const first = outbox()
    const second = outbox()
    first.add(event('a'), 1)
    await vi.advanceTimersByTimeAsync(0)
    const finishFirst = finish
    answer = fail()
    second.add(event('b'), 1)
    await settle()
    first.add(event('c'), 1)
    expect(stored()).toEqual(['a', 'b', 'c'])
    finishFirst()
    answer = fail()
    await settle()
    expect(stored()).toEqual(['b', 'c'])
  })
})

describe('storage that throws', () => {
  test.each(['getItem', 'setItem', 'both'] as const)('%s: works in memory', async (broken) => {
    answer = fail()
    store.broken = broken
    const box = outbox()
    box.add(event('a'), 1)
    box.add(event('b'), 1)
    await settle()
    answer = accept
    sent = []
    await wait(5000)
    expect(sent.flatMap((s) => s.ids)).toEqual(['a', 'b'])
    sent = []
    await wait(600_000)
    expect(sent).toEqual([])
  })

  test('a full storage does not bring back accepted events', async () => {
    answer = fail()
    const box = outbox()
    box.add(event('a'), 1)
    await settle()
    store.broken = 'setItem'
    answer = accept
    sent = []
    await wait(600_000)
    expect(sent.map((s) => s.ids)).toEqual([['a']])
  })

  test('no storage at all', async () => {
    outbox(null).add(event('a'), 1)
    await settle()
    expect(sent.map((s) => s.ids)).toEqual([['a']])
  })

  test.each(['{', '{"not":"a list"}', '[null, {"profileId":"x"}]'])(
    'damaged contents %s are ignored',
    async (damaged) => {
      store.setItem('fig.outbox', damaged)
      outbox().add(event('a'), 1)
      await settle()
      expect(sent.map((s) => s.ids)).toEqual([['a']])
    },
  )
})

test('dispose stops the timer and the listener', async () => {
  answer = fail()
  const box = outbox()
  box.add(event('a'), 1)
  await settle()
  box.dispose()
  sent = []
  page.setVisibility('visible')
  await wait(600_000)
  expect(sent).toEqual([])
})
