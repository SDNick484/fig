// @vitest-environment node
import { describe, expect, test } from 'vitest'
import { parseSaved } from '../player/saved'
import { KEEP_PLAYED, KEEP_RECENT, KEEP_UPCOMING, missingUpcoming, placeAt, upcomingIds } from './dynamic'
import { check, freeze, key, library, orderIds, picks, player, rowIds, seeded, track, trackOf } from './fixtures'
import { peekNext, previous } from './order'
import { Undo } from './undo'
import { emptyWorking } from './working'
import type { Action, TrackLookup, Working } from './working'

const source = { playlistId: 7, name: 'Road trip', revision: 1 }
const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => from + i)

/** An action, or a few that depend on the rows. */
type Step = Action | ((w: Working, run: (w: Working, action: Action) => Working) => Working)

/** Runs steps as well as actions. */
function stepper(info: TrackLookup, seed?: number) {
  const p = player(info, seed)
  const run = (w: Working, ...steps: Step[]): Working =>
    steps.reduce((state, step) => (typeof step === 'function' ? step(state, p.run) : p.run(state, step)), w)
  return { ...p, run }
}

/** The song that a similar list starts from when there is no other. It is in no library. */
const SEED = 5000

/** The two sources of an endless list. Everything in describe.each(KINDS) holds for both. */
const KINDS = [
  {
    kind: 'smart',
    start: (trackIds: number[], playlistId = 3): Step =>
      ({ type: 'startDynamic', playlistId, name: 'Never played', trackIds }),
    source: (playlistId: number): object => ({ playlistId, similar: null }),
  },
  {
    kind: 'similar',
    // It keeps the rows. Without them it is in the state that a smart one starts in.
    start: (trackIds: number[]): Step => (w, run) => {
      const from = w.rows.length ? w : run(w, { type: 'append', trackIds: [SEED] })
      const started = run(from, { type: 'startSimilar', name: 'Never played', picks: picks(trackIds) })
      return started === from ? w : run(started, { type: 'remove', keys: from.order })
    },
    source: (): object => ({ playlistId: null, similar: { skipped: [] } }),
  },
]
type Kind = (typeof KINDS)[number]

const setupFor = ({ start }: Kind) => function setup(tracks = range(1, 200).map((id) => track(id))) {
  const p = stepper(library(tracks))
  /** The key of the first row with this track. */
  const at = (w: Working, id: number) => w.rows.find((row) => row.trackId === id)!.key
  const play = (w: Working, ...ids: number[]) =>
    ids.reduce((state, id) => p.run(state, { type: 'setCurrent', key: at(state, id) }), w)
  const next = (w: Working) => p.run(w, { type: 'setCurrent', key: peekNext(w, p.info, 'button') })
  const back = (w: Working) => p.run(w, { type: 'setCurrent', key: previous(w, 0)!.row, back: true })
  /** An endless list, with the first song playing. */
  const endless = (...ids: number[]) => play(p.run(emptyWorking(), start(ids)), ids[0]!)
  /** A normal playlist with every mode and mark, three songs in. */
  const normal = () => {
    const w = play(p.run(emptyWorking(), { type: 'replace', trackIds: range(101, 108), loadedFrom: source }), 101, 102, 103)
    return p.run(
      w,
      { type: 'setShuffle', shuffle: 'tracks' },
      { type: 'setRepeat', repeat: 'playlist' },
      { type: 'toggleQueue', keys: [at(w, 107)] },
      { type: 'setStopAfter', key: at(w, 105) },
    )
  }
  return { ...p, at, play, next, back, endless, normal }
}
const current = (w: Working) => trackOf(w, w.current)
const modes = (w: Working) => [w.shuffle, w.repeat]

describe.each(KINDS)('starting ($kind)', (one) => {
  const setup = setupFor(one)
  const { start, source: from } = one
  test('replaces the rows, turns the modes off, and keeps the earlier state', () => {
    const { run, normal } = setup()
    const before = normal()
    const w = run(before, start([1, 2, 3]))
    expect(rowIds(w)).toEqual([1, 2, 3])
    expect(w).toMatchObject({
      current: null, place: null, queue: [], history: [], stopAfter: null, shuffle: 'off', repeat: 'off',
      loadedFrom: null, savedIds: [],
      dynamic: { ...from(3), name: 'Never played', recent: [1, 2, 3] },
    })
    expect(w.dynamic!.before).toBe(before)
  })

  test('repeat album goes off, and repeat song stays', () => {
    const { run, list } = setup()
    const started = (repeat: 'album' | 'track') => run(list(9), { type: 'setRepeat', repeat }, start([1])).repeat
    expect([started('album'), started('track')]).toEqual(['off', 'track'])
  })

  test('a second one keeps the first earlier state, and never nests', () => {
    const { run, normal } = setup()
    const before = normal()
    const w = run(before, start([1, 2]), start([5, 6], 4))
    expect(w.dynamic).toMatchObject({ ...from(4), recent: [5, 6] })
    expect(w.dynamic!.before).toBe(before)
  })

  test('without a song nothing is replaced', () => {
    const { run, normal } = setup()
    const w = normal()
    expect(run(w, start([]))).toBe(w)
  })
})

describe.each(KINDS)('a song starts ($kind)', (one) => {
  const setup = setupFor(one)
  test('the next one stays in its place, and played rows over 5 leave from the top', () => {
    const { endless, play } = setup()
    const w = play(endless(...range(1, 10)), 2, 3, 4, 5, 6)
    expect(rowIds(w)).toEqual(range(1, 10))
    const seventh = play(w, 7)
    expect(rowIds(seventh)).toEqual(range(2, 10))
    expect([current(seventh), seventh.history.length]).toEqual([7, 5])
    check(seventh)
  })

  test('one from further down moves up to follow the played ones', () => {
    const { endless, play, next } = setup()
    const w = play(endless(1, 2, 3, 4, 5), 2, 5)
    expect(rowIds(w)).toEqual([1, 2, 5, 3, 4])
    expect(orderIds(w)).toEqual([1, 2, 5, 3, 4])
    expect(current(next(w))).toBe(3)
  })

  test('a queued one moves the same way, and the list goes on from it', () => {
    const { endless, run, next, at } = setup()
    let w = endless(1, 2, 3, 4, 5)
    w = next(run(w, { type: 'toggleQueue', keys: [at(w, 4)] }))
    expect(rowIds(w)).toEqual([1, 4, 2, 3, 5])
    expect([current(w), w.place, w.queue]).toEqual([4, w.current, []])
    expect(current(next(w))).toBe(2)
  })

  test('a played one, chosen again, moves down, and the list goes on with new songs', () => {
    const { endless, play, next, back } = setup()
    const w = play(endless(1, 2, 3, 4, 5), 2, 3, 1)
    expect(rowIds(w)).toEqual([2, 3, 1, 4, 5])
    expect(current(next(w))).toBe(4)
    // Previous goes up the screen, and finds the row once.
    expect([current(back(w)), current(back(back(w)))]).toEqual([3, 2])
    expect(w.history).toHaveLength(2)
  })

  test('the same one again, as with repeat song, changes no row', () => {
    const { endless, play } = setup()
    const w = play(endless(1, 2, 3), 2)
    const again = play(w, 2)
    expect(again.rows).toBe(w.rows)
    expect(again.history).toEqual(w.history)
  })

  test('the same song in two rows: only the row that starts moves', () => {
    const { endless, run } = setup()
    let w = run(endless(1, 2, 3), { type: 'append', trackIds: [2] })
    const [first, second] = [key(w, 1), key(w, 3)]
    w = run(w, { type: 'setCurrent', key: second })
    expect(w.rows.map((row) => row.key)).toEqual([key(w, 0), second, first, w.rows[3]!.key])
    expect(rowIds(w)).toEqual([1, 2, 2, 3])
  })

  test('missing songs that are passed over count as played', () => {
    const { endless, next } = setup(range(1, 9).map((id) => track(id, { missing: id === 2 || id === 3 })))
    const w = next(endless(1, 2, 3, 4, 5))
    expect([rowIds(w), current(w)]).toEqual([[1, 2, 3, 4, 5], 4])
    expect(missingUpcoming(w)).toBe(KEEP_UPCOMING - 1)
  })

  test('Previous moves and trims nothing, and Next then goes the same way again', () => {
    const { endless, play, next, back } = setup()
    const w = play(endless(...range(1, 12)), ...range(2, 8))
    const twice = back(back(w))
    expect(twice.rows).toBe(w.rows)
    expect([current(twice), missingUpcoming(twice)]).toEqual([6, KEEP_UPCOMING - 6])
    const again = next(next(twice))
    expect(again).toEqual(w)
  })

  test('Previous reaches as far as the rows that are kept', () => {
    const { endless, play, back } = setup()
    let w = play(endless(...range(1, 12)), ...range(2, 9))
    for (let i = 0; i < 8; i++) w = back(w)
    expect(current(w)).toBe(4)
  })

  test('stop-after leaves with its row', () => {
    const { endless, play, run, at } = setup()
    let w = endless(...range(1, 9))
    w = play(run(w, { type: 'setStopAfter', key: at(w, 1) }), ...range(2, 6))
    expect(w.stopAfter).toBe(at(w, 1))
    expect(play(w, 7).stopAfter).toBeNull()
  })

  test('a played row that is queued again stays until it has played', () => {
    const { endless, play, run, at, next } = setup()
    let w = play(endless(...range(1, 12)), ...range(2, 6))
    w = run(w, { type: 'toggleQueue', keys: [at(w, 8), at(w, 1)] })
    w = next(w)
    expect(rowIds(w)).toEqual([1, 3, 4, 5, 6, 8, 7, 9, 10, 11, 12])
    w = next(w)
    expect(rowIds(w)).toEqual([3, 4, 5, 6, 8, 1, 7, 9, 10, 11, 12])
    expect([current(w), w.queue]).toEqual([1, []])
  })

  test('the current row removed: the list goes on in its place', () => {
    const { endless, play, run, next } = setup()
    let w = play(endless(1, 2, 3, 4), 2)
    w = run(w, { type: 'remove', keys: [w.current!] })
    expect([w.current, trackOf(w, w.place), missingUpcoming(w)]).toEqual([null, 1, KEEP_UPCOMING - 2])
    expect(current(next(w))).toBe(3)
    const first = endless(1, 2, 3)
    const none = run(first, { type: 'remove', keys: [first.current!] })
    expect([none.place, missingUpcoming(none), current(next(none))]).toEqual([null, KEEP_UPCOMING - 2, 2])
  })
})

describe.each(KINDS)('topping up ($kind)', (one) => {
  const setup = setupFor(one)
  const { start } = one
  test('missingUpcoming is 15 less the rows after the current one, and never negative', () => {
    const { endless, list, run, next } = setup()
    expect(missingUpcoming(list(1))).toBe(0)
    const w = endless(...range(1, 16))
    expect(missingUpcoming(w)).toBe(0)
    expect(missingUpcoming(next(w))).toBe(1)
    expect(missingUpcoming(run(next(w), { type: 'append', trackIds: [50] }))).toBe(0)
    expect(missingUpcoming(run(w, { type: 'append', trackIds: [50, 51] }))).toBe(0)
    expect(missingUpcoming(run(next(w), { type: 'setCurrent', key: null }))).toBe(1)
    expect(missingUpcoming(run(emptyWorking(), start([1, 2])))).toBe(13)
  })

  test('adds at the end, and remembers what it added but not what was added by hand', () => {
    const { endless, run } = setup()
    const w = run(
      endless(1, 2),
      { type: 'append', trackIds: [50] },
      { type: 'insertAfterCurrent', trackIds: [51] },
      { type: 'topUp', picks: picks([3, 4]) },
    )
    expect(rowIds(w)).toEqual([1, 51, 2, 50, 3, 4])
    expect(w.dynamic!.recent).toEqual([1, 2, 3, 4])
    check(w)
  })

  test('leaves out what plays or is upcoming by the time the answer is there', () => {
    const { endless, run, play } = setup()
    const w = run(play(endless(1, 2, 3), 2), { type: 'append', trackIds: [50] })
    expect(upcomingIds(w)).toEqual([2, 3, 50])
    const more = run(w, { type: 'topUp', picks: picks([50, 2, 1, 9]) })
    expect(rowIds(more)).toEqual([1, 2, 3, 50, 1, 9])
    expect(more.dynamic!.recent).toEqual([2, 3, 1, 9])
    expect(run(w, { type: 'topUp', picks: picks([2, 50]) })).toBe(w)
  })

  test('remembers the last 1,000', () => {
    const { endless, run } = setup()
    const w = run(endless(1, 2, 3), { type: 'topUp', picks: picks(range(4, 1002)) })
    expect(w.dynamic!.recent).toEqual(range(3, 1002))
    expect(w.dynamic!.recent).toHaveLength(KEEP_RECENT)
    expect(run(emptyWorking(), start(range(1, 1001))).dynamic!.recent).toEqual(range(2, 1001))
  })

  test('refill replaces the upcoming rows, queued ones too', () => {
    const { endless, play, run, at } = setup()
    let w = play(endless(1, 2, 3, 4), 2)
    w = run(w, { type: 'append', trackIds: [50] }, { type: 'toggleQueue', keys: [at(w, 4)] })
    const filled = run(w, { type: 'refill', picks: picks([8, 2, 9]) })
    expect(rowIds(filled)).toEqual([1, 2, 8, 9])
    expect([current(filled), filled.queue, filled.dynamic!.recent]).toEqual([2, [], [1, 2, 3, 4, 8, 9]])
    check(filled)
  })

  test('refill without a pick keeps the upcoming rows', () => {
    const { endless, run } = setup()
    const w = endless(1, 2, 3)
    expect(run(w, { type: 'refill', picks: picks([]) })).toBe(w)
    expect(run(w, { type: 'refill', picks: picks([1]) })).toBe(w)
  })
})

describe.each(KINDS)('while it is endless ($kind)', (one) => {
  const setup = setupFor(one)
  test('setShuffle does nothing, and setRepeat takes only off and track', () => {
    const { endless, run } = setup()
    const w = endless(1, 2)
    expect(run(w, { type: 'setShuffle', shuffle: 'tracks' })).toBe(w)
    expect(run(w, { type: 'setRepeat', repeat: 'playlist' })).toBe(w)
    expect(run(w, { type: 'setRepeat', repeat: 'album' })).toBe(w)
    const track = run(w, { type: 'setRepeat', repeat: 'track' })
    expect([track.repeat, run(track, { type: 'setRepeat', repeat: 'off' }).repeat]).toEqual(['track', 'off'])
  })

  test('Save as does not make it the saved playlist', () => {
    const { endless, run } = setup()
    const w = endless(1, 2)
    expect(run(w, { type: 'markSaved', loadedFrom: source, trackIds: [1, 2] })).toBe(w)
  })

  test('sort leaves the played rows and the current one in place', () => {
    const { endless, play, run } = setup()
    const w = play(endless(1, 2, 3, 4, 5), 2, 3)
    const sorted = run(w, { type: 'sort', by: 'title', descending: true })
    expect(rowIds(sorted)).toEqual([1, 2, 3, 5, 4])
    expect(run(sorted, { type: 'sort', by: 'title', descending: true })).toBe(sorted)
  })
})

describe.each(KINDS)('ending ($kind)', (one) => {
  const setup = setupFor(one)
  const { start } = one
  const playing = () => {
    const p = setup()
    const before = p.normal()
    return { ...p, before, w: p.play(p.run(before, start(range(1, 8))), 1, 2, 3) }
  }

  test('clear and replace end it, and give back the earlier modes', () => {
    const { run, w } = playing()
    const cleared = run(w, { type: 'clear' })
    expect(cleared).toEqual({ ...emptyWorking(), shuffle: 'tracks', repeat: 'playlist' })
    const replaced = run(w, { type: 'replace', trackIds: [50, 51, 52], loadedFrom: source })
    expect([replaced.dynamic, ...modes(replaced), replaced.loadedFrom]).toEqual([null, 'tracks', 'playlist', source])
    check(replaced)
  })

  test('clear ends one that has no rows left', () => {
    const { run, w } = playing()
    const empty = run(w, { type: 'remove', keys: w.order })
    expect(empty.dynamic).not.toBeNull()
    expect(run(empty, { type: 'clear' }).dynamic).toBeNull()
  })

  test('stopDynamic keeps the rows and marks, and shuffles only what is upcoming', () => {
    const { run, w, at } = playing()
    const marked = run(w, { type: 'toggleQueue', keys: [at(w, 6)] }, { type: 'setStopAfter', key: at(w, 7) })
    const stopped = run(marked, { type: 'stopDynamic' })
    expect(stopped).toMatchObject({
      rows: w.rows, current: w.current, place: w.place, history: w.history, queue: marked.queue,
      stopAfter: marked.stopAfter, shuffle: 'tracks', repeat: 'playlist', dynamic: null, loadedFrom: null,
    })
    expect(orderIds(stopped).slice(0, 3)).toEqual([1, 2, 3])
    expect(orderIds(stopped)).not.toEqual(rowIds(stopped))
    check(stopped)
  })

  test('goBack restores the earlier playlist as it was', () => {
    const { run, w, before } = playing()
    expect(run(w, { type: 'goBack' })).toBe(before)
  })

  test('without the earlier state, stopping keeps the modes, and there is nothing to go back to', () => {
    const { run, w } = playing()
    const lone: Working = { ...w, repeat: 'track', dynamic: { ...w.dynamic!, before: null } }
    expect(run(lone, { type: 'goBack' })).toBe(lone)
    expect(modes(run(lone, { type: 'stopDynamic' }))).toEqual(['off', 'track'])
    expect(run(lone, start([9])).dynamic!.before).toBeNull()
  })

  test('on a normal playlist the actions do nothing', () => {
    const { run, before } = playing()
    const actions: Action[] = [
      { type: 'topUp', picks: picks([1]) }, { type: 'refill', picks: picks([1]) }, { type: 'stopDynamic' }, { type: 'goBack' },
    ]
    for (const action of actions) expect(run(before, action)).toBe(before)
  })
})

describe.each(KINDS)('moving and adding by hand ($kind)', (one) => {
  const setup = setupFor(one)
  const five = () => {
    const p = setup()
    return { ...p, w: p.play(p.endless(1, 2, 3, 4, 5, 6), 2, 3) }
  }

  test('an upcoming row moved above the current one goes right after it', () => {
    const { run, w } = five()
    const above = run(w, { type: 'move', keys: [key(w, 4), key(w, 5)], before: key(w, 0) })
    expect([rowIds(above), current(above)]).toEqual([[1, 2, 3, 5, 6, 4], 3])
    expect(orderIds(above)).toEqual(rowIds(above))
    const onto = run(w, { type: 'move', keys: [key(w, 5)], before: key(w, 2) })
    expect(rowIds(onto)).toEqual([1, 2, 3, 6, 4, 5])
    expect(run(w, { type: 'move', keys: [key(w, 3)], before: key(w, 0) })).toBe(w)
  })

  test('the current row stays, also among others that move', () => {
    const { run, w } = five()
    expect(run(w, { type: 'move', keys: [w.current!], before: null })).toBe(w)
    const others = run(w, { type: 'move', keys: [w.current!, key(w, 3)], before: null })
    expect([rowIds(others), current(others)]).toEqual([[1, 2, 3, 5, 6, 4], 3])
  })

  test('a played row moved down is upcoming again, and Previous no longer goes to it', () => {
    const { run, back, w } = five()
    const down = run(w, { type: 'move', keys: [key(w, 1)], before: key(w, 4) })
    expect(rowIds(down)).toEqual([1, 3, 4, 2, 5, 6])
    check(down)
    expect(current(back(down))).toBe(1)
    const among = run(w, { type: 'move', keys: [key(w, 1), key(w, 5)], before: key(w, 0) })
    expect(rowIds(among)).toEqual([2, 1, 3, 6, 4, 5])
  })

  test('songs dropped above the current one go right after it', () => {
    const { run, w } = five()
    expect(rowIds(run(w, { type: 'insert', trackIds: [50], before: key(w, 0) }))).toEqual([1, 2, 3, 50, 4, 5, 6])
    expect(rowIds(run(w, { type: 'insert', trackIds: [50], before: key(w, 4) }))).toEqual([1, 2, 3, 4, 50, 5, 6])
  })

  test('a row to keep is not trimmed, nor replaced by a refill', () => {
    const { endless, play, run, at } = setup()
    const w = play(endless(...range(1, 12)), ...range(2, 6))
    const kept = run(w, { type: 'setCurrent', key: at(w, 7), keep: key(w, 0) })
    expect(rowIds(kept)).toEqual([1, ...range(3, 12)])
    const filled = run(w, { type: 'refill', picks: picks([50, 9, 51]), keep: at(w, 9) })
    expect(rowIds(filled)).toEqual([...range(1, 6), 9, 50, 51])
  })
})

describe.each(KINDS)('undo ($kind)', (one) => {
  const setup = setupFor(one)
  const { start } = one
  const undone = (p: ReturnType<typeof setup>, w: Working, snapshot: Working) => {
    const after = p.run(w, { type: 'restore', snapshot })
    check(after)
    return after
  }

  test('of clear, replace, stopDynamic, and goBack brings the endless list back', () => {
    const p = setup()
    const w = p.play(p.run(p.normal(), start(range(1, 8)), { type: 'setRepeat', repeat: 'track' }), 1, 2, 3)
    const ends: Action[] = [
      { type: 'clear' }, { type: 'replace', trackIds: [50], loadedFrom: source }, { type: 'stopDynamic' },
    ]
    for (const action of ends) expect(undone(p, p.run(w, action), w)).toEqual(w)
    // The song that is current in the other playlist is not in this one.
    expect(undone(p, p.run(w, { type: 'goBack' }), w)).toEqual({ ...w, current: null })
  })

  test('of the start brings the earlier playlist back, with its modes', () => {
    const p = setup()
    const before = p.normal()
    const started = p.run(before, start(range(1, 8)))
    expect(undone(p, started, before)).toEqual(before)
    expect(undone(p, p.play(started, 1, 2), before)).toEqual({ ...before, current: null })
  })

  test('of an earlier step still works after going back', () => {
    const p = setup()
    const before = p.normal()
    const edited = p.run(before, { type: 'remove', keys: [before.rows[5]!.key] })
    const w = p.run(edited, start([1, 2]), { type: 'goBack' })
    expect(undone(p, w, before)).toEqual(before)
  })

  test('of the start of a second one brings back the first, with the same earlier state', () => {
    const p = setup()
    const before = p.normal()
    const first = p.play(p.run(before, start([1, 2, 3])), 1)
    const after = undone(p, p.run(first, start([5, 6], 4)), first)
    expect(after).toEqual(first)
    expect(after.dynamic!.before).toBe(before)
  })

  test('of a removal takes out the top-up that filled the gap, and forgets it', () => {
    const p = setup()
    const w = p.endless(1, 2, 3, 4)
    const removed = p.run(w, { type: 'remove', keys: [key(w, 2)] }, { type: 'topUp', picks: picks([9]) })
    expect(undone(p, removed, w)).toEqual(w)
  })

  test('of a song added by hand leaves what the list remembers as it was', () => {
    const p = setup()
    const w = p.endless(1, 2, 3)
    expect(undone(p, p.run(w, { type: 'append', trackIds: [2] }), w)).toEqual(w)
    // Song 1 has come round again, and leaves unheard.
    const next = p.play(w, 2)
    const again = p.run(next, { type: 'remove', keys: [key(w, 2)] }, { type: 'topUp', picks: picks([1, 9]) })
    expect(again.dynamic!.recent).toEqual([2, 3, 1, 9])
    expect(undone(p, again, next)).toEqual(next)
  })

  test('after another song has started: it follows the played ones, and nothing is passed over', () => {
    const p = setup()
    const w = p.endless(1, 2, 3, 4, 5, 6)
    const stopped = p.play(p.run(w, { type: 'stopDynamic' }), 4, 6)
    const after = undone(p, stopped, w)
    expect([rowIds(after), current(after)]).toEqual([[1, 4, 6, 2, 3, 5], 6])
    const ended = undone(p, p.run(stopped, { type: 'setCurrent', key: null }), w)
    expect([rowIds(ended), ended.current, trackOf(ended, ended.place)]).toEqual([[1, 4, 6, 2, 3, 5], null, 6])
  })

  test('after Previous the earlier song stays current', () => {
    const p = setup()
    const w = p.play(p.endless(1, 2, 3, 4), 2, 3)
    const after = undone(p, p.back(p.run(w, { type: 'remove', keys: [key(w, 3)] })), w)
    expect([rowIds(after), current(after), after.place]).toEqual([[1, 2, 3, 4], 2, after.current])
  })
})

const RUNS = KINDS.flatMap((kind) => [1, 2, 3].map((seed) => ({ ...kind, seed })))
test.each(RUNS)('2,000 songs with edits by hand ($kind, seed $seed)', ({ start, seed }) => {
  // Songs above 1,100 are only ever added by hand. Few enough match that they come round again.
  const matches = range(1, 1100)
  const info = library(range(1, 1200).map((id) => track(id)))
  const { run } = stepper(info, seed)
  const random = seeded(seed + 100)
  const below = (n: number) => Math.floor(random() * n)
  const hand = new Set([SEED])
  const byHand = () => {
    const ids = Array.from({ length: 1 + below(3) }, () => 1 + below(1200))
    for (const id of ids) hand.add(id)
    return ids
  }

  /** What the server answers. */
  const ask = (count: number, upcoming: number[], recent: number[]): number[] => {
    const out = new Set(upcoming)
    const heard = new Set(recent)
    const found: number[] = []
    // It stops at the last one it needs: this is asked thousands of times.
    const take = (ids: number[], fits: (id: number) => boolean) => {
      for (const id of ids) {
        if (found.length >= count) return
        if (!out.has(id) && fits(id)) found.push(id)
      }
    }
    take(matches, (id) => !heard.has(id))
    take(recent, (id) => id <= 1100)
    return found
  }
  /** Every row the list has added and not taken back, in order. */
  let added: { key: string; trackId: number }[] = []
  let w = freeze(run(emptyWorking(), start(ask(16, [], []))))
  added.push(...w.rows)
  /** Every row that has come with a reason. */
  const reasoned = new Set<string>()
  let undo: Undo

  const step = (action: Action) => {
    w = freeze(run(w, action))
    check(w)
  }
  const pick = (action: 'topUp' | 'refill', count: number, upcoming: number[]) => {
    if (count === 0) return
    const known = new Set(w.rows.map((row) => row.key))
    const last = new Set(added.slice(-KEEP_RECENT).map((row) => row.trackId))
    step({ type: action, picks: picks(ask(count, upcoming, w.dynamic!.recent), [{ kind: 'years' }]) })
    const fresh = w.rows.filter((row) => !known.has(row.key))
    expect(fresh).toHaveLength(count)
    expect(fresh.filter((row) => last.has(row.trackId))).toEqual([])
    added.push(...fresh)
    for (const row of fresh) reasoned.add(row.key)
  }
  const topUp = () => {
    pick('topUp', missingUpcoming(w), upcomingIds(w))
    expect(w.rows.length - 1 - placeAt(w)).toBeGreaterThanOrEqual(KEEP_UPCOMING)
  }

  for (let song = 0; song < 2000; song++) {
    const forward = random() < 0.95 || w.history.length === 0
    const tapped = random() < 0.1 ? w.rows[below(w.rows.length)]!.key : null
    const key = forward ? (tapped ?? peekNext(w, info, 'button')) : previous(w, 0)!.row
    const before = w
    step({ type: 'setCurrent', key, back: !forward })
    undo = new Undo()
    expect(w.current).toBe(key)
    if (forward) {
      const played = w.rows.slice(0, placeAt(w)).map((row) => row.key)
      const over = played.length - KEEP_PLAYED
      if (over > 0) expect(played.filter((k) => !w.queue.includes(k) && k !== before.current)).toEqual([])
    } else expect(w.rows).toBe(before.rows)
    topUp()

    while (random() < 0.4) {
      const some = () => w.rows.filter(() => random() < 0.1).map((row) => row.key)
      const one = () => w.rows[below(w.rows.length)]!.key
      const edits: (() => Action)[] = [
        () => ({ type: 'append', trackIds: byHand() }),
        () => ({ type: 'insertAfterCurrent', trackIds: byHand() }),
        () => ({ type: 'insert', trackIds: byHand(), before: one() }),
        () => ({ type: 'remove', keys: some() }),
        () => ({ type: 'move', keys: some(), before: random() < 0.2 ? null : one() }),
        () => ({ type: 'sort', by: 'title', descending: random() < 0.5 }),
        () => ({ type: 'toggleQueue', keys: some().slice(0, 2) }),
        () => ({ type: 'queueNext', keys: some().slice(0, 2) }),
        () => ({ type: 'setStopAfter', key: one() }),
        () => ({ type: 'setRepeat', repeat: (['off', 'track', 'album', 'playlist'] as const)[below(4)]! }),
        () => ({ type: 'setShuffle', shuffle: 'tracks' }),
      ]
      const roll = random()
      const snapshot = roll < 0.2 ? undo.undo() : null
      if (snapshot) {
        const upcoming = new Set(w.rows.slice(placeAt(w) + 1).map((row) => row.key))
        step({ type: 'restore', snapshot })
        const there = new Set(w.rows.map((row) => row.key))
        added = added.filter((row) => !upcoming.has(row.key) || there.has(row.key))
      } else if (roll < 0.25) {
        undo.push(w)
        pick('refill', KEEP_UPCOMING, w.current === null ? [] : [trackOf(w, w.current)!])
      } else {
        undo.push(w)
        const upcoming = w.rows.slice(placeAt(w) + 1).map((row) => row.key)
        const action = edits[below(edits.length)]!()
        step(action)
        const seeds = w.dynamic!.similar?.seeds
        if (seeds && 'trackIds' in action) expect(seeds).toEqual(expect.arrayContaining(action.trackIds))
        // Nothing done by hand makes a song count as played, unheard.
        const played = new Set(w.rows.slice(0, placeAt(w) + 1).map((row) => row.key))
        expect(upcoming.filter((k) => played.has(k))).toEqual([])
      }
      topUp()
    }

    if (song % 100 === 0) {
      expect(w.dynamic!.similar?.seeds.filter((id) => !hand.has(id)) ?? []).toEqual([])
      expect(w.rows.filter((row) => row.why)).toEqual(w.rows.filter((row) => reasoned.has(row.key)))
      const expected = [...new Set(added.map((row) => row.trackId).reverse())].slice(0, KEEP_RECENT).reverse()
      expect(w.dynamic!.recent).toEqual(expected)
      const saved = { working: w, positionMs: 0 }
      expect(parseSaved(JSON.parse(JSON.stringify(saved)))).toStrictEqual(saved)
    }
  }
  expect(added.length).toBeGreaterThan(2000)
})
