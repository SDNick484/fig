// @vitest-environment node
// What is particular to a list of similar songs. What holds for every endless list is in
// dynamic.test.ts, which runs for this kind too.
import { describe, expect, test } from 'vitest'
import { ADD_SIMILAR, MOST_SEEDS, missingUpcoming } from './dynamic'
import { check, key, library, orderIds, picks, player, rowIds, track, trackOf } from './fixtures'
import { peekNext, previous } from './order'
import type { Action, Reason, Working } from './working'
import { emptyWorking } from './working'

const source = { playlistId: 7, name: 'Road trip', revision: 1 }
const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => from + i)
const similarTo = (trackIds: number[], why?: Reason[]): Action =>
  ({ type: 'startSimilar', name: 'Road trip', picks: picks(trackIds, why) })
const why: Reason[] = [{ kind: 'similarArtist', name: 'Alex' }, { kind: 'years' }]

const p = player(library(range(1, 1200).map((id) => track(id))))
const { run, list, info } = p
const at = (w: Working, id: number) => w.rows.find((row) => row.trackId === id)!.key
const play = (w: Working, ...ids: number[]) =>
  ids.reduce((state, id) => run(state, { type: 'setCurrent', key: at(state, id) }), w)
const current = (w: Working) => trackOf(w, w.current)
const next = (w: Working) => run(w, { type: 'setCurrent', key: peekNext(w, info, 'button') })
const back = (w: Working) => run(w, { type: 'setCurrent', key: previous(w, 0)!.row, back: true })
const historyIds = (w: Working) => w.history.map((one) => trackOf(w, one))
const undone = (w: Working, snapshot: Working) => {
  const after = run(w, { type: 'restore', snapshot })
  check(after)
  return after
}

test('the numbers of the contract', () => {
  expect([MOST_SEEDS, ADD_SIMILAR]).toEqual([500, 15])
})

describe('keep playing similar songs', () => {
  const saved = () => play(run(emptyWorking(), { type: 'replace', trackIds: range(1, 6), loadedFrom: source }), 1, 2, 3)

  test('keeps the rows, the song that plays, and the marks, and the upcoming songs play first', () => {
    const before = run(
      saved(),
      { type: 'toggleQueue', keys: [at(saved(), 6)] },
      { type: 'setRepeat', repeat: 'playlist' },
    )
    const marked = run(before, { type: 'toggleQueue', keys: [key(before, 5)] }, { type: 'setStopAfter', key: key(before, 4) })
    const w = run(marked, similarTo([20, 21], why))
    check(w)
    expect(rowIds(w)).toEqual([1, 2, 3, 4, 5, 6, 20, 21])
    expect(w.rows.slice(0, 6)).toEqual(marked.rows)
    expect(w).toMatchObject({
      current: marked.current, place: marked.place, history: marked.history, queue: marked.queue,
      stopAfter: marked.stopAfter, shuffle: 'off', repeat: 'off', loadedFrom: null, savedIds: [],
    })
    expect(w.dynamic).toEqual({
      playlistId: null, name: 'Road trip', similar: { seeds: [1, 2, 3, 4, 5, 6], skipped: [] }, recent: [20, 21],
      before: marked,
    })
    expect(w.dynamic!.before).toBe(marked)
    expect(missingUpcoming(w)).toBe(10)
    const plain = run(saved(), similarTo([20, 21]))
    expect(current(next(plain))).toBe(4)
    expect(current(next(next(next(next(plain)))))).toBe(20)
  })

  test('the same song twice counts once as a starting song, and both rows stay', () => {
    const w = run(list(1, 2, 1, 3, 2), similarTo([20]))
    expect(rowIds(w)).toEqual([1, 2, 1, 3, 2, 20])
    expect(w.dynamic!.similar!.seeds).toEqual([1, 2, 3])
  })

  test('songs that are in the list by now are left out, and each pick comes once', () => {
    expect(rowIds(run(list(1, 2), similarTo([2, 20, 20, 21])))).toEqual([1, 2, 20, 21])
  })

  test('does nothing in an empty list, or without a song to add', () => {
    expect(run(emptyWorking(), similarTo([20])).dynamic).toBeNull()
    const w = saved()
    for (const ids of [[], [1, 6]]) expect(run(w, similarTo(ids))).toBe(w)
  })

  test('with more than 500 rows, 500 are taken evenly', () => {
    const seedsOf = (ids: number[]) => run(list(...ids), similarTo([1200])).dynamic!.similar!.seeds
    expect(seedsOf(range(1, 500))).toEqual(range(1, 500))
    for (const count of [501, 750, 1100]) {
      const seeds = seedsOf(range(1, count))
      expect(seeds).toHaveLength(MOST_SEEDS)
      const gaps = seeds.map((id, i) => id - (seeds[i - 1] ?? 0))
      const step = count / MOST_SEEDS
      expect(Math.min(...gaps)).toBeGreaterThanOrEqual(Math.floor(step))
      expect(Math.max(...gaps)).toBeLessThanOrEqual(Math.ceil(step))
      expect(count - seeds.at(-1)!).toBeLessThanOrEqual(step)
    }
    // Repeats do not use up places.
    expect(seedsOf([...range(1, 400), ...range(1, 400)])).toEqual(range(1, 400))
  })

  test('a shuffled list goes on in the order it was playing in, and nothing unheard counts as played', () => {
    let before = run(list(...range(1, 12)), { type: 'setShuffle', shuffle: 'tracks' })
    before = next(next(next(before)))
    const w = run(before, similarTo([20]))
    check(w)
    expect(rowIds(w)).toEqual([...orderIds(before), 20])
    expect(w.rows.map((row) => row.key)).toEqual(expect.arrayContaining(before.rows.map((row) => row.key)))
    expect([current(w), historyIds(w)]).toEqual([current(before), orderIds(before).slice(0, 2)])
    expect(current(next(w))).toBe(current(next(before)))
  })

  test('a queued song that plays follows the played ones, and the list goes on as it would have', () => {
    let before = play(list(...range(1, 6)), 1, 2)
    before = next(run(before, { type: 'toggleQueue', keys: [at(before, 5)] }))
    const w = run(before, similarTo([20]))
    check(w)
    expect([rowIds(w), current(w)]).toEqual([[1, 2, 5, 3, 4, 6, 20], 5])
    expect([current(next(w)), current(next(before))]).toEqual([3, 3])
    expect(undone(w, before)).toEqual(before)
  })

  test('Previous goes up the screen only, so that it never passes over an upcoming song', () => {
    const w = run(play(list(...range(1, 8)), 7, 3, 1, 4), similarTo([20]))
    expect(historyIds(w)).toEqual([1])
    expect(current(back(w))).toBe(1)
    // The end was reached: the last song is one that has played.
    const ended = run(play(list(1, 2), 1, 2), { type: 'setCurrent', key: null }, similarTo([20]))
    expect([ended.current, current(back(ended)), current(next(ended))]).toEqual([null, 2, 20])
  })

  test('from an endless list it keeps the rows and the first earlier state', () => {
    const before = saved()
    const smart = play(run(before, { type: 'startDynamic', playlistId: 3, name: 'Any', trackIds: [30, 31] }), 30)
    const w = run(smart, similarTo([20]))
    expect(rowIds(w)).toEqual([30, 31, 20])
    expect(w.dynamic).toMatchObject({ playlistId: null, similar: { seeds: [30, 31] }, recent: [20] })
    expect(w.dynamic!.before).toBe(before)
    const again = run(w, { type: 'startDynamic', playlistId: 3, name: 'Any', trackIds: [40] })
    expect(again.dynamic).toMatchObject({ playlistId: 3, similar: null })
    expect(again.dynamic!.before).toBe(before)
  })
})

describe('the starting songs', () => {
  const endless = () => run(play(list(1, 2, 3), 1), similarTo([20, 21]))
  const seeds = (w: Working) => w.dynamic!.similar!.seeds

  test.each<[string, (w: Working) => Action]>([
    ['at the end', () => ({ type: 'append', trackIds: [50, 2, 50, 20] })],
    ['next', () => ({ type: 'insertAfterCurrent', trackIds: [50, 2, 50, 20] })],
    ['in between', (w) => ({ type: 'insert', trackIds: [50, 2, 50, 20], before: key(w, 2) })],
  ])('songs added by hand join them, and undo takes them out: %s', (_name, action) => {
    const w = endless()
    const more = run(w, action(w))
    check(more)
    expect(seeds(more)).toEqual([1, 2, 3, 50, 20])
    expect(undone(more, w)).toEqual(w)
  })

  test('what the list adds never does', () => {
    const w = endless()
    const more = run(
      w, { type: 'topUp', picks: picks([22]) }, { type: 'refill', picks: picks([23]) },
      { type: 'addSimilar', picks: picks([24]) }, { type: 'append', trackIds: [] },
    )
    expect(rowIds(more)).toEqual([1, 23, 24])
    expect(more.dynamic!.similar).toBe(w.dynamic!.similar)
  })

  test('undo of an addition also works after a top-up, and forgets that', () => {
    const w = endless()
    const more = run(w, { type: 'append', trackIds: [50] }, { type: 'topUp', picks: picks([22], why) })
    expect(more.dynamic!.recent).toEqual([20, 21, 22])
    expect(undone(more, w)).toEqual(w)
  })

  test('never more than 500: new ones are in, and the others are still taken evenly', () => {
    const w = run(list(...range(1, 500)), similarTo([1200]))
    const more = run(w, { type: 'append', trackIds: range(601, 700) })
    check(more)
    expect(seeds(more).slice(400)).toEqual(range(601, 700))
    expect(seeds(more).filter((id) => id <= 250)).toHaveLength(200)
    const most = run(w, { type: 'append', trackIds: range(501, 1100) })
    check(most)
    expect(seeds(most)).toHaveLength(MOST_SEEDS)
    expect(Math.min(...seeds(most))).toBeGreaterThan(500)
  })

  test('undo keeps what has been skipped since', () => {
    const skip = (w: Working, ...skipped: number[]): Working =>
      ({ ...w, dynamic: { ...w.dynamic!, similar: { ...w.dynamic!.similar!, skipped } } })
    const w = skip(endless(), 20)
    const more = skip(run(w, { type: 'append', trackIds: [50] }), 20, 21)
    expect(undone(more, w)).toEqual(skip(w, 20, 21))
  })
})

describe('add similar songs', () => {
  test('adds to the end, once each, with their reasons, and is one step to undo', () => {
    const w = play(run(emptyWorking(), { type: 'replace', trackIds: [1, 2, 3], loadedFrom: source }), 1)
    const more = run(w, { type: 'addSimilar', picks: [...picks([20, 2, 20], why), ...picks([21])] })
    check(more)
    expect(more.rows.slice(0, 3)).toEqual(w.rows)
    expect(more.rows.slice(3)).toEqual([
      { key: key(more, 3), trackId: 20, why }, { key: key(more, 4), trackId: 21 },
    ])
    expect(more).toMatchObject({ current: w.current, loadedFrom: source, savedIds: [1, 2, 3], dynamic: null })
    expect(undone(more, w)).toEqual(w)
  })

  test('without a song to add it does nothing', () => {
    const w = list(1, 2)
    for (const ids of [[], [2, 1]]) expect(run(w, { type: 'addSimilar', picks: picks(ids) })).toBe(w)
  })

  test('mixes into the upcoming songs of a shuffled list, as Append does', () => {
    const w = next(run(list(1, 2, 3), { type: 'setShuffle', shuffle: 'tracks' }))
    const more = run(w, { type: 'addSimilar', picks: picks([20, 21]) })
    check(more)
    expect([rowIds(more).slice(3), more.order[0]]).toEqual([[20, 21], w.current])
  })

  test('leaves an endless list, of either kind, as it is', () => {
    const smart = run(emptyWorking(), { type: 'startDynamic', playlistId: 3, name: 'Any', trackIds: [1, 2] })
    for (const w of [smart, run(list(1, 2), similarTo([3]))]) {
      const more = run(w, { type: 'addSimilar', picks: picks([20]) })
      expect(rowIds(more)).toEqual([...rowIds(w), 20])
      expect(more.dynamic).toBe(w.dynamic)
      expect(undone(more, w)).toEqual(w)
    }
  })
})

describe('a skip', () => {
  const endless = () => run(play(list(1, 2), 1), similarTo([20, 21]))
  const skip = (w: Working, ...ids: number[]) =>
    ids.reduce((state, trackId) => run(state, { type: 'skip', trackId }), w)

  test('is noted once for each song that the list added', () => {
    const w = run(endless(), { type: 'topUp', picks: picks([22]) })
    const after = skip(w, 20, 22, 20)
    check(after)
    expect(after).toEqual({ ...w, dynamic: { ...w.dynamic, similar: { seeds: [1, 2], skipped: [22, 20] } } })
    expect(skip(after, 20)).toBe(after)
  })

  test('of any other song, or in another kind of list, changes nothing', () => {
    // A starting song, one that is not here, one added once, and one added by hand as well.
    const w = run(endless(), { type: 'addSimilar', picks: picks([30]) }, { type: 'append', trackIds: [20] })
    for (const id of [1, 99, 30, 20]) expect(skip(w, id)).toBe(w)
    const normal = list(1, 2)
    const smart = run(normal, { type: 'startDynamic', playlistId: 3, name: 'Any', trackIds: [30] })
    expect([skip(normal, 1), skip(smart, 30)]).toEqual([normal, smart])
  })

  test('undo keeps it, and the 1,000 latest are kept', () => {
    const w = endless()
    expect(undone(skip(run(w, { type: 'append', trackIds: [50] }), 20), w)).toEqual(skip(w, 20))
    const many = run(w, { type: 'topUp', picks: picks(range(100, 1090)) }, { type: 'topUp', picks: picks(range(1091, 1097)) })
    const all = [20, 21, ...range(100, 1097)]
    expect(skip(many, ...all).dynamic!.similar!.skipped).toEqual(all.slice(-1000))
  })
})

test('the reasons move with their row, and leave with it', () => {
  const reasons = (w: Working) => w.rows.map((row) => row.why?.[0]?.kind ?? null)
  let w = run(play(list(1, 2), 1), similarTo([20], [{ kind: 'years' }]))
  w = run(w, { type: 'topUp', picks: [{ trackId: 21, why: [{ kind: 'sitting' }] }, { trackId: 22, why: [] }] })
  expect(reasons(w)).toEqual([null, null, 'years', 'sitting', null])
  expect(Object.keys(w.rows[4]!)).toEqual(['key', 'trackId'])
  w = run(w, { type: 'move', keys: [at(w, 21)], before: at(w, 2) })
  expect([rowIds(w), reasons(w)]).toEqual([[1, 21, 2, 20, 22], [null, 'sitting', null, 'years', null]])
  w = play(run(w, { type: 'sort', by: 'title', descending: false }), 20)
  expect([rowIds(w), reasons(w)]).toEqual([[1, 20, 2, 21, 22], [null, 'years', null, 'sitting', null]])
  w = run(w, { type: 'refill', picks: picks([30], [{ kind: 'playlist' }]) }, { type: 'stopDynamic' })
  expect([rowIds(w), reasons(w)]).toEqual([[1, 20, 30], [null, 'years', 'playlist']])
})

describe('undo when the rows are shared with the earlier playlist', () => {
  /** Played 5, 1, 2, 1 again, and then 3, with 6 queued and a stop after 4. */
  const earlier = () => {
    const w = play(list(...range(1, 8)), 5, 1, 2, 1, 3)
    return run(w, { type: 'toggleQueue', keys: [at(w, 6)] }, { type: 'setStopAfter', key: at(w, 4) })
  }

  test('of the start gives back what the start left out: the place, the order, and the history', () => {
    const before = earlier()
    expect(undone(run(before, similarTo([20])), before)).toEqual(before)
    const shuffled = run(before, { type: 'setShuffle', shuffle: 'albums' }, { type: 'setRepeat', repeat: 'album' })
    expect(undone(run(shuffled, similarTo([20])), shuffled)).toEqual(shuffled)
  })

  test('of the start keeps marks that were used since', () => {
    const before = earlier()
    const w = run(before, similarTo([20]), { type: 'toggleQueue', keys: [at(before, 6), at(before, 7)] })
    expect(undone(w, before)).toEqual({ ...before, queue: [at(before, 7)] })
  })

  /** Five songs on, with other marks, and a song added by hand. */
  const later = (before: Working) => {
    const w = play(run(before, similarTo([20, 21])), 6, 4, 5)
    return run(
      w, { type: 'append', trackIds: [50] }, { type: 'toggleQueue', keys: [at(w, 8)] },
      { type: 'setStopAfter', key: at(w, 7) },
    )
  }

  test('of going back brings the endless list back as it was, with its own marks', () => {
    const before = earlier()
    const w = later(before)
    const wentBack = run(w, { type: 'goBack' })
    expect(wentBack).toBe(before)
    // The player marks no row while another song is heard.
    expect(undone(run(wentBack, { type: 'setCurrent', key: null }), w)).toEqual(w)
  })

  test('of going back, with a song of the earlier playlist playing: the list goes on after it', () => {
    const before = earlier()
    const w = later(before)
    const after = undone(run(w, { type: 'goBack' }), w)
    expect([current(after), after.queue, after.stopAfter]).toEqual([3, w.queue, w.stopAfter])
    // Song 3 follows song 5, so that nothing heard since comes round again.
    expect(rowIds(after)).toEqual([1, 2, 6, 4, 5, 3, 7, 8, 20, 21, 50])
    expect(after.dynamic).toBe(w.dynamic)
    // A song started since is not to be heard twice either.
    const played = undone(play(run(w, { type: 'goBack' }), 7), w)
    expect([current(played), rowIds(played).slice(-4)]).toEqual([7, [8, 20, 21, 50]])
  })

  test('of stopping brings the list back with the marks of now', () => {
    const w = later(earlier())
    const stopped = run(w, { type: 'stopDynamic' })
    expect(undone(stopped, w)).toEqual(w)
    const unqueued = run(stopped, { type: 'toggleQueue', keys: [at(w, 8)] })
    expect(undone(unqueued, w)).toEqual({ ...w, queue: [] })
  })
})
