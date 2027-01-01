import { describe, expect, test } from 'vitest'
import { key, library, player, rowIds, track } from './fixtures'
import { peekNext } from './order'
import { Undo } from './undo'
import { emptyWorking } from './working'
import type { Action, Working } from './working'

const source = { playlistId: 7, name: 'Road trip', revision: 1 }

function setup() {
  const p = player(library([track(1), track(2), track(3)]))
  const undo = new Undo()
  const change = (w: Working, action: Action): Working => {
    undo.push(w)
    return p.run(w, action)
  }
  const back = (w: Working): Working => p.run(w, { type: 'restore', snapshot: undo.undo()! })
  return { ...p, undo, change, back }
}

describe('undo', () => {
  test('says which step is the last one', () => {
    const undo = new Undo()
    expect(undo.last).toBeNull()
    const [one, two] = [emptyWorking(), emptyWorking()]
    undo.push(one)
    undo.push(two)
    expect(undo.last).toBe(two)
    undo.undo()
    expect(undo.last).toBe(one)
  })

  test('keeps 20 steps', () => {
    const { undo, change, list } = setup()
    let w = list()
    for (let i = 0; i < 25; i++) w = change(w, { type: 'append', trackIds: [i] })
    let last: Working | null = null
    let steps = 0
    for (let s = undo.undo(); s; s = undo.undo()) {
      last = s
      steps++
    }
    expect(steps).toBe(20)
    expect(last!.rows).toHaveLength(5)
  })

  test('restores rows but does not change what is playing', () => {
    const { list, run, change, back } = setup()
    let w = list(1, 2, 3)
    w = run(w, { type: 'setCurrent', key: key(w, 0) })
    const removed = change(w, { type: 'remove', keys: [key(w, 2)] })
    const moved = run(removed, { type: 'setCurrent', key: key(w, 1) }, { type: 'setRepeat', repeat: 'track' })
    const after = back(moved)
    expect(after.rows).toEqual(w.rows)
    expect([after.current, after.place, after.repeat]).toEqual([key(w, 1), key(w, 1), 'track'])
    expect(after.history).toEqual([key(w, 0)])
  })

  test('after undoing the removal of the playing row, next does not replay it', () => {
    const { list, run, change, back, info } = setup()
    let w = list(1, 2, 3, 4)
    w = run(w, { type: 'setCurrent', key: key(w, 1) })
    const removed = change(w, { type: 'remove', keys: [key(w, 1)] })
    expect(peekNext(back(removed), info, 'ended')).toBe(key(w, 2))
    const queued = change(run(w, { type: 'toggleQueue', keys: [key(w, 3)] }, { type: 'setCurrent', key: key(w, 3) }), {
      type: 'remove',
      keys: [key(w, 1)],
    })
    expect(peekNext(back(queued), info, 'ended')).toBe(key(w, 2))
  })

  test('the playing row gets its mark back after a clear', () => {
    const { list, run, change, back } = setup()
    let w = list(1, 2)
    w = run(w, { type: 'setCurrent', key: key(w, 1) })
    const after = back(change(w, { type: 'clear' }))
    expect(after).toEqual(w)
  })

  test('undoing an add of the playing row leaves no row marked', () => {
    const { list, run, change, back } = setup()
    let w = list(1)
    w = run(w, { type: 'setCurrent', key: key(w, 0) })
    let added = change(w, { type: 'append', trackIds: [2] })
    added = run(added, { type: 'setCurrent', key: key(added, 1) })
    const after = back(added)
    expect([after.current, after.place]).toEqual([null, key(w, 0)])
  })

  test('removed rows get their marks back, and used marks stay used', () => {
    const { list, run, change, back } = setup()
    let w = list(1, 2, 3)
    w = run(w, { type: 'toggleQueue', keys: [key(w, 0), key(w, 2)] }, { type: 'setStopAfter', key: key(w, 2) })
    const removed = change(w, { type: 'remove', keys: [key(w, 2)] })
    const played = run(removed, { type: 'setCurrent', key: key(w, 0) })
    const after = back(played)
    expect([after.queue, after.stopAfter]).toEqual([[key(w, 2)], key(w, 2)])
  })

  test('a replaced playlist comes back with the name it was loaded from', () => {
    const { run, change, back, list } = setup()
    const w = run(list(), { type: 'replace', trackIds: [1, 2], loadedFrom: source })
    const after = back(change(w, { type: 'replace', trackIds: [3], loadedFrom: null }))
    expect([rowIds(after), after.loadedFrom, after.savedIds]).toEqual([[1, 2], source, [1, 2]])
  })

  test('a save made since the step is not undone', () => {
    const { run, change, back, list } = setup()
    const w = run(list(), { type: 'replace', trackIds: [1, 2], loadedFrom: source })
    const edited = change(w, { type: 'remove', keys: [key(w, 1)] })
    const saved = { ...source, revision: 2 }
    const after = back(run(edited, { type: 'markSaved', loadedFrom: saved, trackIds: [1] }))
    expect([after.loadedFrom, after.savedIds]).toEqual([saved, [1]])
  })

  test('under shuffle the old order comes back, or a new one if the mode changed', () => {
    const { list, run, change, back } = setup()
    let w = run(list(1, 2, 3), { type: 'setShuffle', shuffle: 'tracks' })
    w = run(w, { type: 'setCurrent', key: w.order[0]! })
    expect(back(change(w, { type: 'remove', keys: [w.order[2]!] })).order).toEqual(w.order)
    const plain = list(1, 2, 3)
    const playing = run(plain, { type: 'setCurrent', key: key(plain, 2) })
    const sorted = change(playing, { type: 'remove', keys: [key(plain, 0)] })
    const after = back(run(sorted, { type: 'setShuffle', shuffle: 'tracks' }))
    expect([...after.order].sort()).toEqual([...plain.order].sort())
    expect(after.order[0]).toBe(key(plain, 2))
  })
})
