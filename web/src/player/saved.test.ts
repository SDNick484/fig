import { describe, expect, test } from 'vitest'
import { key, picks, player } from '../playlist/fixtures'
import type { Action, Reason } from '../playlist/working'
import { parseSaved } from './saved'

const { run, list } = player()
const three = list(1, 2, 2)
const working = run(
  three,
  { type: 'setCurrent', key: key(three, 1) },
  { type: 'toggleQueue', keys: [key(three, 2)] },
  { type: 'setShuffle', shuffle: 'tracks' },
  { type: 'markSaved', loadedFrom: { playlistId: 4, name: 'Morning', revision: 0 }, trackIds: [1, 2] },
)

test('what was saved comes back the same', () => {
  const saved = { working, positionMs: 1234 }
  expect(parseSaved(JSON.parse(JSON.stringify(saved)))).toEqual(saved)
})

test('a position that makes no sense is the beginning', () => {
  for (const positionMs of [undefined, -1, 'x', null]) {
    expect(parseSaved({ working, positionMs })?.positionMs).toBe(0)
  }
})

test.each([
  ['a track id that is none', { rows: [{ key: 'a', trackId: '1' }] }],
  ['the same row twice', { rows: [working.rows[0], working.rows[0]] }],
  ['an order that lacks a row', { order: working.order.slice(1) }],
  ['an order with a row twice', { order: [working.order[0], working.order[0], working.order[1]] }],
  ['a current row that is not there', { current: 'gone' }],
  ['a queued row that is not there', { queue: ['gone'] }],
  ['no place', { place: undefined }],
  ['an unknown mode', { repeat: 'forever' }],
  ['half a saved playlist', { loadedFrom: { name: 'Morning' } }],
  ['saved ids that are none', { savedIds: [null] }],
])('damaged: %s', (_name, change) => {
  expect(parseSaved({ working: { ...working, ...change }, positionMs: 0 })).toBeNull()
})

test.each([null, 'text', {}, { working: null }])('not a state at all: %j', (value) => {
  expect(parseSaved(value)).toBeNull()
})

const why: Reason[] = [{ kind: 'sameArtist', name: 'Alex' }, { kind: 'playlist' }]
const starts: { kind: string; start: Action }[] = [
  { kind: 'smart', start: { type: 'startDynamic', playlistId: 9, name: 'Never played', trackIds: [5, 6, 7] } },
  { kind: 'similar', start: { type: 'startSimilar', name: 'Never played', picks: picks([5, 6, 7], why) } },
]

describe.each(starts)('an endless list ($kind)', ({ start }) => {
  const endless = run(
    working,
    start,
    { type: 'setRepeat', repeat: 'track' },
  )
  const parse = (w: unknown) => parseSaved(JSON.parse(JSON.stringify({ working: w, positionMs: 0 })))?.working
  const withDynamic = (change: object) => ({ ...endless, dynamic: { ...endless.dynamic, ...change } })
  const plain = { ...endless, dynamic: null }

  test('comes back the same, with the playlist it replaced', () => {
    expect(parse(endless)).toEqual(endless)
    expect(parse(withDynamic({ before: null }))).toEqual(withDynamic({ before: null }))
  })

  test('a state from version 1 has none', () => {
    const old: Partial<typeof working> = { ...working }
    delete old.dynamic
    expect(parse(old)).toStrictEqual(working)
    // The replaced playlist may be as old.
    expect(parse(withDynamic({ before: old }))).toEqual(endless)
  })

  test.each([
    ['not an object', 'yes'],
    ['no smart playlist', { ...endless.dynamic, playlistId: 0 }],
    ['neither a smart playlist nor starting songs', { ...endless.dynamic, playlistId: null, similar: null }],
    ['a smart playlist and starting songs', { ...endless.dynamic, playlistId: 9, similar: { seeds: [1], skipped: [] } }],
    ['starting songs of the wrong shape', { ...endless.dynamic, playlistId: null, similar: [1, 2] }],
    ['no starting songs', { ...endless.dynamic, playlistId: null, similar: { seeds: [], skipped: [] } }],
    ['a starting song that is none', { ...endless.dynamic, playlistId: null, similar: { seeds: [1, '2'], skipped: [] } }],
    ['no list of skipped songs', { ...endless.dynamic, playlistId: null, similar: { seeds: [1] } }],
    ['a skipped song that is none', { ...endless.dynamic, playlistId: null, similar: { seeds: [1], skipped: [null] } }],
    ['no name', { ...endless.dynamic, name: null }],
    ['no recent songs', { ...endless.dynamic, recent: undefined }],
    ['a recent song that is none', { ...endless.dynamic, recent: [5, 'x'] }],
    ['a damaged replaced playlist', { ...endless.dynamic, before: { ...working, order: [] } }],
    ['a replaced playlist that is none', { ...endless.dynamic, before: 'x' }],
  ])('damaged, %s: it is dropped, and the rows are kept', (_name, dynamic) => {
    expect(parse({ ...endless, dynamic })).toEqual(plain)
  })

  test('is dropped with modes or an order it cannot have', () => {
    const order = [...endless.order].reverse()
    for (const change of [{ shuffle: 'tracks' }, { repeat: 'playlist' }, { order }]) {
      expect(parse({ ...endless, ...change })).toEqual({ ...plain, ...change })
    }
  })

  test('the replaced playlist is never endless itself, and only 1,000 songs are remembered', () => {
    expect(parse(withDynamic({ before: endless }))!.dynamic!.before).toEqual(plain)
    const recent = Array.from({ length: 1001 }, (_, i) => i + 1)
    expect(parse(withDynamic({ recent }))!.dynamic!.recent).toEqual(recent.slice(1))
  })
})

const parse = (w: unknown) => parseSaved(JSON.parse(JSON.stringify({ working: w, positionMs: 0 })))?.working

test('an endless list saved by phase 2, without `similar`, loads and goes on', () => {
  const now = run(working, starts[0]!.start)
  const old: Partial<NonNullable<typeof now.dynamic>> = { ...now.dynamic! }
  delete old.similar
  const loaded = parse({ ...now, dynamic: old })!
  expect(loaded).toStrictEqual(now)
  const more = run(loaded, { type: 'topUp', picks: picks([8]) }, { type: 'append', trackIds: [9] })
  expect(more.rows.map((row) => row.trackId)).toEqual([5, 6, 7, 8, 9])
  expect(more.dynamic).toEqual({ ...now.dynamic, recent: [5, 6, 7, 8] })
})

test('starting songs and skipped ones come back once each, and no more than there can be', () => {
  const now = run(working, starts[1]!.start)
  const load = (seeds: number[], skipped: number[]) =>
    parse({ ...now, dynamic: { ...now.dynamic, similar: { seeds, skipped } } })!.dynamic!.similar!
  expect(load([3, 1, 3], [6, 6, 5])).toEqual({ seeds: [3, 1], skipped: [6, 5] })
  const many = Array.from({ length: 1001 }, (_, i) => i + 1)
  expect(load(many, many).seeds).toHaveLength(500)
  expect(load(many, many).skipped).toEqual(many.slice(1))
})

describe('the reasons for a song', () => {
  const picked = run(working, { type: 'addSimilar', picks: picks([5], why) })
  const withWhy = (value: unknown) =>
    ({ ...picked, rows: picked.rows.map((row) => (row.why ? { ...row, why: value } : row)) })
  const without = { ...picked, rows: picked.rows.map(({ key, trackId }) => ({ key, trackId })) }

  test('come back with their row, also in the replaced playlist', () => {
    expect(parse(picked)).toStrictEqual(picked)
    const endless = run(picked, { type: 'startDynamic', playlistId: 9, name: 'Any', trackIds: [6] })
    expect(parse(endless)!.dynamic!.before).toStrictEqual(picked)
    for (const kind of ['similarArtist', 'sameArtist', 'genre'] as const) {
      expect(parse(withWhy([{ kind, name: 'Rock' }]))!.rows.at(-1)!.why).toEqual([{ kind, name: 'Rock' }])
    }
    for (const kind of ['years', 'playlist', 'sitting'] as const) {
      expect(parse(withWhy([{ kind }]))!.rows.at(-1)!.why).toEqual([{ kind }])
    }
  })

  test.each([
    ['text', 'years'], ['null', null], ['none', []], ['an unknown kind', [{ kind: 'mood' }]],
    ['a kind without its name', [{ kind: 'years' }, { kind: 'genre' }]], ['a name that is none', [{ kind: 'genre', name: 3 }]],
    ['a kind every object has', [{ kind: 'constructor' }]], ['no reason', [null]], ['too many', [...why, { kind: 'years' }]],
  ])('damaged, %s: they are dropped, and the row stays', (_name, value) => {
    expect(parse(withWhy(value))).toStrictEqual(without)
  })
})
