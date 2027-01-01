import { describe, expect, test } from 'vitest'
import { key, library, orderIds, player, rowIds, track, trackOf } from './fixtures'
import { peekNext, previous } from './order'
import type { Action, TrackLookup, Working } from './working'

/** Plays the answers of peekNext one after another and returns the track IDs. */
function follow(
  run: (w: Working, ...a: Action[]) => Working,
  info: TrackLookup,
  start: Working,
  steps: number,
): [number[], Working] {
  let w = start
  const heard: number[] = []
  for (let i = 0; i < steps; i++) {
    const next = peekNext(w, info, 'ended')
    if (next === null) break
    heard.push(trackOf(w, next)!)
    w = run(w, { type: 'setCurrent', key: next })
  }
  return [heard, w]
}

describe('next', () => {
  test('follows the queue, then the order, then the repeat mode', () => {
    const { list, run, info } = player()
    let w = list(1, 2, 3, 4)
    w = run(w, { type: 'setCurrent', key: key(w, 0) }, { type: 'toggleQueue', keys: [key(w, 2)] })
    const [heard, end] = follow(run, info, w, 10)
    expect(heard).toEqual([3, 2, 3, 4])
    const again = run(end, { type: 'setRepeat', repeat: 'playlist' })
    expect(peekNext(again, info, 'ended')).toBe(key(w, 0))
  })

  test('a row played from the queue does not move the place in the order', () => {
    const { list, run, info } = player()
    let w = list(1, 2, 3)
    w = run(w, { type: 'setCurrent', key: key(w, 0) }, { type: 'toggleQueue', keys: [key(w, 2)] })
    w = run(w, { type: 'setCurrent', key: key(w, 2) })
    expect(w.place).toBe(key(w, 0))
    expect(peekNext(w, info, 'ended')).toBe(key(w, 1))
  })

  test('a queued row that is next in the order anyway is heard once', () => {
    const { list, run, info } = player()
    let w = list(1, 2, 3)
    w = run(w, { type: 'setCurrent', key: key(w, 0) }, { type: 'toggleQueue', keys: [key(w, 1)] })
    expect(follow(run, info, w, 10)[0]).toEqual([2, 3])
  })

  test('a queued row from another album does not end repeat album', () => {
    const { list, run, info } = player(
      library([1, 2, 3].map((id) => track(id, { album: id === 2 ? 'Other' : 'Same', trackNo: id }))),
    )
    let w = list(1, 2, 3)
    w = run(
      w,
      { type: 'setCurrent', key: key(w, 0) },
      { type: 'setRepeat', repeat: 'album' },
      { type: 'queueNext', keys: [key(w, 1)] },
    )
    expect(follow(run, info, w, 5)[0]).toEqual([2, 3, 1, 3, 1])
  })

  test('at the end with repeat off there is nothing, for both reasons', () => {
    const { list, run, info } = player()
    let w = list(1)
    w = run(w, { type: 'setCurrent', key: key(w, 0) })
    expect(peekNext(w, info, 'ended')).toBeNull()
    expect(peekNext(w, info, 'button')).toBeNull()
  })

  test('an empty playlist has no next', () => {
    const { list, info } = player()
    expect(peekNext(list(), info, 'button')).toBeNull()
  })

  test('repeat track applies when a track ends, not to the button', () => {
    const { list, run, info } = player()
    let w = list(1, 2)
    w = run(w, { type: 'setCurrent', key: key(w, 0) }, { type: 'setRepeat', repeat: 'track' })
    expect(peekNext(w, info, 'ended')).toBe(key(w, 0))
    expect(peekNext(w, info, 'button')).toBe(key(w, 1))
    w = run(w, { type: 'toggleQueue', keys: [key(w, 1)] })
    expect(peekNext(w, info, 'ended')).toBe(key(w, 1))
  })

  test('missing tracks are skipped, in the queue too, and unknown ones are not', () => {
    const info = library([track(2, { missing: true })])
    const { list, run } = player(info)
    let w = list(1, 2, 3)
    w = run(w, { type: 'setCurrent', key: key(w, 0) }, { type: 'toggleQueue', keys: [key(w, 1)] })
    expect(peekNext(w, info, 'ended')).toBe(key(w, 2))
  })

  test('if all are missing the answer is null', () => {
    const info = library([track(1, { missing: true }), track(2, { missing: true })])
    const { list, run } = player(info)
    let w = list(1, 2)
    w = run(w, { type: 'toggleQueue', keys: [key(w, 0)] })
    for (const repeat of ['off', 'track', 'album', 'playlist'] as const) {
      const set = run(w, { type: 'setRepeat', repeat }, { type: 'setCurrent', key: null })
      expect(peekNext(set, info, 'ended')).toBeNull()
      expect(peekNext(set, info, 'button')).toBeNull()
    }
  })

  test('stop-after ends playback at that row, but not for the button', () => {
    const { list, run, info } = player()
    let w = list(1, 2)
    w = run(w, { type: 'setCurrent', key: key(w, 0) }, { type: 'setStopAfter', key: key(w, 0) })
    expect(peekNext(w, info, 'ended')).toBeNull()
    expect(peekNext(w, info, 'button')).toBe(key(w, 1))
    w = run(w, { type: 'useStopAfter' })
    expect(peekNext(w, info, 'ended')).toBe(key(w, 1))
  })

  test('repeat album stays inside the album of the place in the order', () => {
    const info = library([
      track(1, { album: 'A' }), track(2, { album: 'A' }), track(3, { album: 'B' }), track(4, { album: 'B' }),
    ])
    const { list, run } = player(info)
    let w = list(1, 2, 3, 4)
    w = run(w, { type: 'setRepeat', repeat: 'album' }, { type: 'setCurrent', key: key(w, 0) })
    expect(follow(run, info, w, 4)[0]).toEqual([2, 1, 2, 1])
    expect(peekNext(run(w, { type: 'setCurrent', key: key(w, 1) }), info, 'button')).toBe(key(w, 0))
  })

  test('repeat album on a track with no album just goes on', () => {
    const info = library([track(1, { album: '' }), track(2, { album: '' })])
    const { list, run } = player(info)
    let w = list(1, 2)
    w = run(w, { type: 'setRepeat', repeat: 'album' }, { type: 'setCurrent', key: key(w, 0) })
    expect(follow(run, info, w, 4)[0]).toEqual([2])
  })
})

describe('shuffle', () => {
  const ids = Array.from({ length: 30 }, (_, i) => i + 1)

  test('puts the current row first and never changes the rows', () => {
    const { list, run } = player()
    let w = list(...ids)
    w = run(w, { type: 'setCurrent', key: key(w, 9) })
    for (const shuffle of ['tracks', 'albums', 'off'] as const) {
      const after = run(w, { type: 'setShuffle', shuffle })
      expect(after.rows).toEqual(w.rows)
      expect([...after.order].sort()).toEqual([...w.order].sort())
      expect(after.current).toBe(key(w, 9))
      if (shuffle !== 'off') expect(after.order[0]).toBe(key(w, 9))
      else expect(after.order).toEqual(w.order)
    }
    expect(run(w, { type: 'setShuffle', shuffle: 'tracks' }).order).not.toEqual(w.order)
  })

  test('every row plays once', () => {
    const { list, run, info } = player()
    const w = run(list(...ids), { type: 'setShuffle', shuffle: 'tracks' })
    const [heard] = follow(run, info, w, 100)
    expect([...heard].sort((a, b) => a - b)).toEqual(ids)
  })

  test('added rows land after the current one, at random places', () => {
    const { list, run } = player()
    let w = run(list(...ids), { type: 'setShuffle', shuffle: 'tracks' })
    w = run(w, { type: 'setCurrent', key: w.order[10]! })
    const before = w.order.slice(0, 11)
    const after = run(w, { type: 'append', trackIds: [101, 102, 103, 104, 105] })
    expect(after.order.slice(0, 11)).toEqual(before)
    const places = orderIds(after).flatMap((id, i) => (id > 100 ? [i] : []))
    expect(places).toHaveLength(5)
    expect(places.at(-1)! - places[0]!).toBeGreaterThan(4)
    expect(rowIds(after).slice(-5)).toEqual([101, 102, 103, 104, 105])
  })

  test('insertAfterCurrent plays next while shuffled', () => {
    const { list, run, info } = player()
    let w = run(list(...ids), { type: 'setShuffle', shuffle: 'tracks' })
    w = run(w, { type: 'setCurrent', key: w.order[3]! }, { type: 'insertAfterCurrent', trackIds: [101, 102] })
    expect(follow(run, info, w, 2)[0]).toEqual([101, 102])
  })

  test.each(['off', 'tracks', 'albums'] as const)(
    'with shuffle %s, added rows that play next are heard once, before the queue, and the order goes on',
    (shuffle) => {
      const { list, run, info } = player()
      const playNext = (w: Working, ...trackIds: number[]) => {
        const added = run(w, { type: 'insertAfterCurrent', trackIds })
        const keys = added.rows.filter((row) => trackIds.includes(row.trackId)).map((row) => row.key)
        return run(added, { type: 'queueNext', keys })
      }
      let w = run(list(...ids), { type: 'setShuffle', shuffle })
      w = run(w, { type: 'setCurrent', key: w.order[3]! })
      const upcoming = orderIds(w).slice(4)
      const queued = upcoming[5]!
      w = run(w, { type: 'toggleQueue', keys: [w.order[9]!] })
      w = playNext(playNext(w, 101, 102), 103)
      expect(follow(run, info, w, 100)[0]).toEqual([103, 101, 102, queued, ...upcoming])
    },
  )

  // Three albums of four tracks. Rows hold them back to front.
  const songs = Array.from({ length: 12 }, (_, i) =>
    track(i + 1, { album: `Album ${Math.floor(i / 4)}`, trackNo: (i % 4) + 1 }),
  )
  const backwards = songs.map((s) => s.id).reverse()
  const albumOf = (id: number) => Math.floor((id - 1) / 4)
  const runs = (list: number[]) =>
    list.map(albumOf).filter((a, i, all) => a !== all[i - 1])

  test('album shuffle keeps album order inside each album', () => {
    const { list, run } = player(library(songs))
    const orders = new Set<string>()
    for (let i = 0; i < 20; i++) {
      const w = run(list(...backwards), { type: 'setShuffle', shuffle: 'albums' })
      expect(runs(orderIds(w))).toHaveLength(3)
      for (let a = 0; a < 3; a++) {
        const inAlbum = orderIds(w).filter((id) => albumOf(id) === a)
        expect(inAlbum).toEqual([...inAlbum].sort((x, y) => x - y))
      }
      orders.add(runs(orderIds(w)).join())
    }
    expect(orders.size).toBeGreaterThan(1)
  })

  test('album shuffle starts at the current row, goes on with its album, and ends with what it skipped', () => {
    const { list, run } = player(library(songs))
    let w = list(...songs.map((s) => s.id))
    w = run(w, { type: 'setCurrent', key: key(w, 5) }, { type: 'setShuffle', shuffle: 'albums' })
    expect(orderIds(w).slice(0, 3)).toEqual([6, 7, 8])
    expect(orderIds(w).at(-1)).toBe(5)
  })

  test('album shuffle adds tracks to their album, and new albums between the others', () => {
    const more = [...songs, track(20, { album: 'New', trackNo: 2 }), track(21, { album: 'New', trackNo: 1 })]
    const { list, run } = player(library(more))
    for (let i = 0; i < 20; i++) {
      let w = run(list(1, 2, 5, 9, 10), { type: 'setShuffle', shuffle: 'albums' })
      w = run(w, { type: 'setCurrent', key: w.order[0]! })
      const first = albumOf(orderIds(w)[0]!)
      w = run(w, { type: 'append', trackIds: [20, 6, 21, 3] })
      const heard = orderIds(w)
      const groups = heard.map((id) => (id >= 20 ? 'new' : String(albumOf(id))))
      expect(groups.filter((g, at) => g !== groups[at - 1])).toHaveLength(4)
      expect(groups[0]).toBe(String(first))
      expect(heard.indexOf(21) + 1).toBe(heard.indexOf(20))
      if (first !== 0) expect(heard.indexOf(3)).toBeGreaterThan(heard.indexOf(2))
    }
  })

  test('repeating a shuffled playlist shuffles again', () => {
    const { list, run, info } = player()
    const w = run(list(...ids), { type: 'setRepeat', repeat: 'playlist' }, { type: 'setShuffle', shuffle: 'tracks' })
    const [first, end] = follow(run, info, w, ids.length)
    const [second] = follow(run, info, end, ids.length)
    expect([...second].sort((a, b) => a - b)).toEqual(ids)
    expect(second).not.toEqual(first)
  })

  test('the row promised as next is the one that starts the new round', () => {
    const { list, run, info } = player()
    let w = run(list(1, 2, 3, 4), { type: 'setRepeat', repeat: 'playlist' }, { type: 'setShuffle', shuffle: 'tracks' })
    w = follow(run, info, w, 4)[1]
    const promised = peekNext(w, info, 'ended')!
    const after = run(w, { type: 'setCurrent', key: promised })
    expect([after.current, after.order[0]]).toEqual([promised, promised])
  })

  test('turning shuffle off goes on from the current row', () => {
    const { list, run, info } = player()
    let w = run(list(1, 2, 3, 4), { type: 'setShuffle', shuffle: 'tracks' })
    w = run(w, { type: 'setCurrent', key: key(w, 1) }, { type: 'setShuffle', shuffle: 'off' })
    expect(peekNext(w, info, 'ended')).toBe(key(w, 2))
  })
})

describe('previous', () => {
  test('restarts above 5 seconds, and otherwise follows history', () => {
    const { list, run } = player()
    let w = list(1, 2, 3)
    w = run(w, { type: 'setCurrent', key: key(w, 2) }, { type: 'setCurrent', key: key(w, 0) })
    expect(previous(w, 5001)).toEqual({ row: key(w, 0), restart: true })
    expect(previous(w, 5000)).toEqual({ row: key(w, 2), restart: false })
  })

  test('going back does not loop between two rows', () => {
    const { list, run, info } = player()
    let w = list(1, 2, 3)
    for (const i of [0, 1, 2]) w = run(w, { type: 'setCurrent', key: key(w, i) })
    for (const expected of [1, 0]) {
      const back = previous(w, 0)!
      expect(back.row).toBe(key(w, expected))
      w = run(w, { type: 'setCurrent', key: back.row, back: true })
    }
    expect(previous(w, 0)).toEqual({ row: key(w, 0), restart: true })
    expect(peekNext(w, info, 'button')).toBe(key(w, 1))
  })

  test('skips removed rows', () => {
    const { list, run } = player()
    let w = list(1, 2, 3)
    for (const i of [0, 1, 2]) w = run(w, { type: 'setCurrent', key: key(w, i) })
    const after = run(w, { type: 'remove', keys: [key(w, 1)] })
    expect(previous(after, 0)).toEqual({ row: key(w, 0), restart: false })
  })

  test('has nothing to give before anything played', () => {
    const { list } = player()
    expect(previous(list(1), 0)).toBeNull()
    expect(previous(list(1), 9000)).toBeNull()
  })

  test('history stays a bounded size', () => {
    const { list, run } = player()
    let w = list(1, 2)
    for (let i = 0; i < 1200; i++) w = run(w, { type: 'setCurrent', key: key(w, i % 2) })
    expect(w.history.length).toBe(500)
  })
})
