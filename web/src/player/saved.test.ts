import { expect, test } from 'vitest'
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
