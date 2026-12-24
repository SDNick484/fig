// @vitest-environment node
import { expect, test } from 'vitest'
import { library, player, track } from './fixtures'
import { emptyWorking } from './working'
import type { Action, Working } from './working'

const ids = Array.from({ length: 10000 }, (_, i) => i)
const info = library(
  ids.map((i) => track(i, { title: `Song ${(i * 7919) % 10007}`, album: `Album ${i % 800}`, trackNo: i % 14 })),
)
const { run } = player(info)

/** The best of twenty, so that a busy machine does not fail the test. */
function time(w: Working, action: Action): number {
  let best = Infinity
  for (let i = 0; i < 20; i++) {
    const start = performance.now()
    run(w, action)
    best = Math.min(best, performance.now() - start)
  }
  return best
}

test('10,000 rows: append, sort, and shuffle each take well under 50 ms', () => {
  const full = run(emptyWorking(), { type: 'append', trackIds: ids })
  const shuffled = run(full, { type: 'setShuffle', shuffle: 'albums' })
  const timings = {
    append: time(emptyWorking(), { type: 'append', trackIds: ids }),
    appendShuffled: time(shuffled, { type: 'append', trackIds: ids.slice(0, 1000) }),
    sort: time(full, { type: 'sort', by: 'title', descending: false }),
    tracks: time(full, { type: 'setShuffle', shuffle: 'tracks' }),
    albums: time(full, { type: 'setShuffle', shuffle: 'albums' }),
    remove: time(full, { type: 'remove', keys: full.order.slice(0, 5000) }),
  }
  for (const [name, ms] of Object.entries(timings)) expect(ms, name).toBeLessThan(50)
})
