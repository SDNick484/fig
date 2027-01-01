import { describe, expect, test } from 'vitest'
import { key, library, orderIds, player, rowIds, track, trackOf } from './fixtures'
import { peekNext } from './order'
import { apply, emptyWorking, isChanged } from './working'
import type { Working } from './working'

const source = { playlistId: 7, name: 'Road trip', revision: 1 }

describe('adding rows', () => {
  test('append gives every row its own key, and the order follows the rows', () => {
    const { list } = player()
    const w = list(1, 2, 1)
    expect(rowIds(w)).toEqual([1, 2, 1])
    expect(new Set(w.rows.map((r) => r.key)).size).toBe(3)
    expect(w.order).toEqual(w.rows.map((r) => r.key))
  })

  test('keys stay unique when the random source repeats itself', () => {
    const w = apply(emptyWorking(), { type: 'append', trackIds: [1, 2, 3] }, library(), () => 0.5)
    expect(new Set(w.rows.map((r) => r.key)).size).toBe(3)
  })

  test('insertAfterCurrent puts rows after the playing one', () => {
    const { list, run } = player()
    let w = list(1, 2, 3)
    w = run(w, { type: 'setCurrent', key: key(w, 0) }, { type: 'insertAfterCurrent', trackIds: [8, 9] })
    expect(rowIds(w)).toEqual([1, 8, 9, 2, 3])
    expect(orderIds(w)).toEqual([1, 8, 9, 2, 3])
  })

  test('insertAfterCurrent with nothing playing puts rows first', () => {
    const { list, run } = player()
    expect(rowIds(run(list(1, 2), { type: 'insertAfterCurrent', trackIds: [9] }))).toEqual([9, 1, 2])
  })

  test('adding nothing changes nothing', () => {
    const { list, run } = player()
    const w = list(1)
    expect(run(w, { type: 'append', trackIds: [] })).toBe(w)
  })
})

describe('inserting at a place', () => {
  test('insert puts rows before the given one, or at the end with null', () => {
    const { run, list } = player()
    const w = list(1, 2, 3)
    expect(rowIds(run(w, { type: 'insert', trackIds: [8, 9], before: key(w, 1) }))).toEqual([1, 8, 9, 2, 3])
    expect(rowIds(run(w, { type: 'insert', trackIds: [8], before: null }))).toEqual([1, 2, 3, 8])
    expect(rowIds(run(w, { type: 'insert', trackIds: [8], before: 'gone' }))).toEqual([1, 2, 3, 8])
    expect(run(w, { type: 'insert', trackIds: [], before: null })).toBe(w)
  })

  test('with shuffle on, inserted rows join the order after the current one', () => {
    const { run, list } = player()
    let w = list(1, 2, 3)
    w = run(w, { type: 'setCurrent', key: key(w, 0) }, { type: 'setShuffle', shuffle: 'tracks' })
    w = run(w, { type: 'insert', trackIds: [9], before: key(w, 0) })
    expect(rowIds(w)).toEqual([9, 1, 2, 3])
    expect(w.order).toHaveLength(4)
    expect(orderIds(w)[0]).toBe(1)
  })
})

describe('removing and replacing', () => {
  function marked() {
    const p = player()
    let w = p.list(1, 2, 3, 4)
    w = p.run(
      w,
      { type: 'setCurrent', key: key(w, 0) },
      { type: 'setCurrent', key: key(w, 1) },
      { type: 'toggleQueue', keys: [key(w, 3), key(w, 1)] },
      { type: 'setStopAfter', key: key(w, 1) },
    )
    return { ...p, w }
  }

  test('remove drops the row from the order, queue, stop-after, history, and current', () => {
    const { run, w } = marked()
    const after = run(w, { type: 'remove', keys: [key(w, 0), key(w, 1)] })
    expect(rowIds(after)).toEqual([3, 4])
    expect(after.order).toEqual(after.rows.map((r) => r.key))
    expect(after.queue).toEqual([key(w, 3)])
    expect(after.stopAfter).toBeNull()
    expect(after.history).toEqual([])
    expect(after.current).toBeNull()
    expect(after.place).toBeNull()
  })

  test('removing the current row keeps the place in the order', () => {
    const { list, run, info } = player()
    let w = list(1, 2, 3)
    w = run(w, { type: 'setCurrent', key: key(w, 1) }, { type: 'remove', keys: [key(w, 1)] })
    expect(w.current).toBeNull()
    expect(w.place).toBe(key(w, 0))
    expect(trackOf(w, peekNext(w, info, 'ended'))).toBe(3)
  })

  test('clear empties the playlist and forgets where it was loaded from', () => {
    const { run, w } = marked()
    const loaded = run(w, { type: 'markSaved', loadedFrom: source, trackIds: [1, 2, 3, 4] })
    expect(run(loaded, { type: 'clear' })).toEqual(emptyWorking())
  })

  test('clear and replace keep the repeat and shuffle modes', () => {
    const { run, w } = marked()
    const modes = run(w, { type: 'setRepeat', repeat: 'playlist' }, { type: 'setShuffle', shuffle: 'tracks' })
    for (const after of [run(modes, { type: 'clear' }), run(modes, { type: 'replace', trackIds: [5], loadedFrom: null })]) {
      expect([after.repeat, after.shuffle]).toEqual(['playlist', 'tracks'])
    }
  })

  test('replace starts again, and next gives the first row', () => {
    const { run, w, info } = marked()
    const after = run(w, { type: 'replace', trackIds: [5, 6], loadedFrom: source })
    expect(rowIds(after)).toEqual([5, 6])
    expect([after.current, after.place, after.stopAfter]).toEqual([null, null, null])
    expect([after.queue, after.history]).toEqual([[], []])
    expect(after.loadedFrom).toEqual(source)
    expect(after.savedIds).toEqual([5, 6])
    expect(peekNext(after, info, 'ended')).toBe(key(after, 0))
  })
})

describe('moving and sorting', () => {
  test('move puts rows before another one, in their own order', () => {
    const { list, run } = player()
    const w = list(1, 2, 3, 4)
    const moved = run(w, { type: 'move', keys: [key(w, 3), key(w, 1)], before: key(w, 0) })
    expect(rowIds(moved)).toEqual([2, 4, 1, 3])
    expect(orderIds(moved)).toEqual([2, 4, 1, 3])
    expect(rowIds(run(w, { type: 'move', keys: [key(w, 0)], before: null }))).toEqual([2, 3, 4, 1])
    expect(rowIds(run(w, { type: 'move', keys: [key(w, 1)], before: key(w, 1) }))).toEqual([1, 2, 3, 4])
  })

  const songs = [
    track(1, { title: 'beta', year: 1999, lengthMs: 3 }),
    track(2, { title: 'Alpha', year: null, lengthMs: 1 }),
    track(3, { title: 'alpha', year: 1980, lengthMs: 2 }),
    track(4, { title: 'Gamma', year: 1999, lengthMs: 4 }),
  ]

  test('sort is stable and reorders the rows', () => {
    const { list, run } = player(library(songs))
    const w = list(1, 2, 3, 4)
    const sorted = run(w, { type: 'sort', by: 'title', descending: false })
    expect(rowIds(sorted)).toEqual([2, 3, 1, 4])
    expect(sorted.order).toEqual(sorted.rows.map((r) => r.key))
    expect(rowIds(run(w, { type: 'sort', by: 'title', descending: true }))).toEqual([4, 1, 2, 3])
  })

  test('rows without a value, and tracks not loaded yet, sort last both ways', () => {
    const { list, run } = player(library(songs))
    const w = list(99, 2, 1, 3, 4)
    expect(rowIds(run(w, { type: 'sort', by: 'year', descending: false }))).toEqual([3, 1, 4, 99, 2])
    expect(rowIds(run(w, { type: 'sort', by: 'year', descending: true }))).toEqual([1, 4, 3, 99, 2])
    expect(rowIds(run(w, { type: 'sort', by: 'length', descending: false }))).toEqual([2, 3, 1, 4, 99])
  })

  test('sorting keeps the queue, stop-after, current, and a shuffled order', () => {
    const { list, run } = player(library(songs))
    let w = list(1, 2, 3, 4)
    w = run(
      w,
      { type: 'setCurrent', key: key(w, 0) },
      { type: 'toggleQueue', keys: [key(w, 2)] },
      { type: 'setStopAfter', key: key(w, 3) },
      { type: 'setShuffle', shuffle: 'tracks' },
    )
    const sorted = run(w, { type: 'sort', by: 'title', descending: false })
    expect(sorted.order).toEqual(w.order)
    expect([sorted.current, sorted.queue, sorted.stopAfter, sorted.history]).toEqual([
      w.current, w.queue, w.stopAfter, w.history,
    ])
  })
})

describe('marks', () => {
  test('the same track twice: queue, stop-after, and current affect one row', () => {
    const { list, run } = player()
    let w = list(5, 5)
    w = run(
      w,
      { type: 'setCurrent', key: key(w, 0) },
      { type: 'toggleQueue', keys: [key(w, 1)] },
      { type: 'setStopAfter', key: key(w, 1) },
    )
    expect([w.current, w.queue, w.stopAfter]).toEqual([key(w, 0), [key(w, 1)], key(w, 1)])
    w = run(w, { type: 'setCurrent', key: key(w, 1) })
    expect([w.current, w.queue, w.stopAfter]).toEqual([key(w, 1), [], key(w, 1)])
  })

  test('toggleQueue adds to the end and takes out again', () => {
    const { list, run } = player()
    const w = list(1, 2, 3)
    const queued = run(w, { type: 'toggleQueue', keys: [key(w, 2), key(w, 0)] })
    expect(queued.queue).toEqual([key(w, 2), key(w, 0)])
    expect(run(queued, { type: 'toggleQueue', keys: [key(w, 2)] }).queue).toEqual([key(w, 0)])
  })

  test('queueNext puts rows at the front of the queue, and moves queued ones there', () => {
    const { list, run } = player()
    let w = list(1, 2, 3, 4)
    w = run(w, { type: 'toggleQueue', keys: [key(w, 0), key(w, 1)] })
    w = run(w, { type: 'queueNext', keys: [key(w, 3), key(w, 1)] })
    expect(w.queue).toEqual([key(w, 3), key(w, 1), key(w, 0)])
    w = run(w, { type: 'queueNext', keys: [key(w, 2)] })
    expect(w.queue).toEqual([key(w, 2), key(w, 3), key(w, 1), key(w, 0)])
    expect(run(w, { type: 'queueNext', keys: [key(w, 2)] })).toBe(w)
  })

  test('unknown row keys are ignored', () => {
    const { list, run } = player()
    const w = list(1)
    expect(run(w, { type: 'setCurrent', key: 'nope' })).toBe(w)
    expect(run(w, { type: 'setStopAfter', key: 'nope' })).toBe(w)
    expect(run(w, { type: 'toggleQueue', keys: ['nope'] })).toBe(w)
    expect(run(w, { type: 'queueNext', keys: ['nope'] })).toBe(w)
    expect(run(w, { type: 'remove', keys: ['nope'] })).toBe(w)
  })

  test('useStopAfter clears the mark only once its row is the current one', () => {
    const { list, run } = player()
    let w = list(1, 2)
    w = run(w, { type: 'setStopAfter', key: key(w, 1) }, { type: 'setCurrent', key: key(w, 0) })
    expect(run(w, { type: 'useStopAfter' })).toBe(w)
    w = run(w, { type: 'setCurrent', key: key(w, 1) }, { type: 'useStopAfter' })
    expect(w.stopAfter).toBeNull()
  })
})

describe('saved playlists', () => {
  test('isChanged compares track IDs in order with savedIds', () => {
    const { run } = player()
    const w = run(emptyWorking(), { type: 'replace', trackIds: [1, 2], loadedFrom: source })
    expect(isChanged(w)).toBe(false)
    expect(isChanged(run(w, { type: 'append', trackIds: [3] }))).toBe(true)
    expect(isChanged(run(w, { type: 'move', keys: [key(w, 1)], before: key(w, 0) }))).toBe(true)
    expect(isChanged(run(w, { type: 'remove', keys: [key(w, 1)] }))).toBe(true)
    expect(isChanged(run(w, { type: 'setCurrent', key: key(w, 1) }))).toBe(false)
  })

  test('a playlist that was never saved is not marked changed', () => {
    expect(isChanged(player().list(1))).toBe(false)
  })

  test('markSaved records what was saved, even if the rows have moved on', () => {
    const { list, run } = player()
    const w = list(1, 2)
    const saved = run(w, { type: 'markSaved', loadedFrom: source, trackIds: [1, 2] })
    expect([saved.loadedFrom, saved.savedIds, isChanged(saved)]).toEqual([source, [1, 2], false])
    const late = run(list(1, 2, 3), { type: 'markSaved', loadedFrom: source, trackIds: [1, 2] })
    expect(isChanged(late)).toBe(true)
  })
})

test('a working playlist survives JSON', () => {
  const { list, run } = player()
  let w: Working = list(1, 2, 3)
  w = run(w, { type: 'setCurrent', key: key(w, 0) }, { type: 'setShuffle', shuffle: 'tracks' })
  expect(JSON.parse(JSON.stringify(w))).toStrictEqual(w)
})
