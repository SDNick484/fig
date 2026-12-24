// @vitest-environment node
import { expect, test } from 'vitest'
import { library, player, seeded, track } from './fixtures'
import { peekNext, previous } from './order'
import { Undo } from './undo'
import { emptyWorking } from './working'
import type { Action, Working } from './working'

function freeze<T>(value: T): T {
  if (typeof value === 'object' && value !== null && !Object.isFrozen(value)) {
    Object.freeze(value)
    Object.values(value).forEach(freeze)
  }
  return value
}

function check(w: Working): void {
  const keys = w.rows.map((r) => r.key)
  const known = new Set(keys)
  expect(known.size).toBe(keys.length)
  expect([...w.order].sort()).toEqual([...keys].sort())
  if (w.shuffle === 'off') expect(w.order).toEqual(keys)
  for (const key of [...w.queue, ...w.history, w.stopAfter, w.current, w.place]) {
    if (key !== null) expect(known.has(key)).toBe(true)
  }
  expect(new Set(w.queue).size).toBe(w.queue.length)
}

test.each([1, 2, 3])('random actions keep the invariants (seed %i)', (seed) => {
  const info = library(
    Array.from({ length: 30 }, (_, i) =>
      track(i, { album: i % 7 === 0 ? '' : `Album ${i % 5}`, trackNo: i % 6, missing: i % 9 === 0 }),
    ),
  )
  const { run } = player(info, seed)
  const random = seeded(seed + 100)
  const below = (n: number) => Math.floor(random() * n)
  const pick = <T>(items: readonly T[]) => items[below(items.length)]!
  const ids = () => Array.from({ length: below(5) }, () => below(35))
  const undo = new Undo()
  let w = freeze(emptyWorking())

  for (let step = 0; step < 2000; step++) {
    const some = () => w.rows.filter(() => random() < 0.2).map((r) => r.key)
    const one = () => (w.rows.length ? pick(w.rows).key : 'none')
    const edits: (() => Action)[] = [
      () => ({ type: 'append', trackIds: ids() }),
      () => ({ type: 'insertAfterCurrent', trackIds: ids() }),
      () => ({ type: 'remove', keys: some() }),
      () => ({ type: 'move', keys: some(), before: random() < 0.2 ? null : one() }),
      () => ({ type: 'sort', by: pick(['title', 'album', 'length'] as const), descending: random() < 0.5 }),
    ]
    const others: (() => Action)[] = [
      () => ({ type: 'toggleQueue', keys: some() }),
      () => ({ type: 'setStopAfter', key: random() < 0.3 ? null : one() }),
      () => ({ type: 'useStopAfter' }),
      () => ({ type: 'setRepeat', repeat: pick(['off', 'track', 'album', 'playlist'] as const) }),
      () => ({ type: 'setShuffle', shuffle: pick(['off', 'tracks', 'albums'] as const) }),
      () => ({ type: 'setCurrent', key: one() }),
      () => ({ type: 'setCurrent', key: peekNext(w, info, pick(['ended', 'button'] as const)) }),
      () => {
        const back = previous(w, 0)
        return { type: 'setCurrent', key: back?.row ?? null, back: true }
      },
    ]
    const roll = random()
    let action: Action
    if (roll < 0.01) action = { type: 'clear' }
    else if (roll < 0.02) action = { type: 'replace', trackIds: ids(), loadedFrom: null }
    else if (roll < 0.08) {
      const snapshot = undo.undo()
      action = snapshot ? { type: 'restore', snapshot } : { type: 'useStopAfter' }
    } else if (roll < 0.4) {
      undo.push(w)
      action = pick(edits)()
    } else action = pick(others)()

    const before = w
    w = freeze(run(w, action))
    check(w)
    if (action.type === 'setShuffle') expect(w.rows).toBe(before.rows)
    const next = peekNext(w, info, 'button')
    if (next !== null) expect(info(w.rows.find((r) => r.key === next)!.trackId)?.missing).not.toBe(true)
  }
  expect(JSON.parse(JSON.stringify(w))).toStrictEqual(w)
})
