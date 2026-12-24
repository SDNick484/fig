import { describe, expect, test } from 'vitest'
import { key, player } from '../playlist/fixtures'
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

describe('an endless list', () => {
  const endless = run(
    working,
    { type: 'startDynamic', playlistId: 9, name: 'Never played', trackIds: [5, 6, 7] },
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
