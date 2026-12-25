// Asking for similar songs, once and endlessly. What holds for every endless list is in
// endless.test.ts, and the state is in ../playlist/similar.test.ts.
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import { track } from '../playlist/fixtures'
import type { Reason } from '../playlist/working'
import * as toast from '../ui/Toast'
import { commands } from './commands'
import { settled } from './fakeAudio'
import { errors, resetPlayer, setup, type NextBody, type Setup } from './testPlayer'

const messages = vi.spyOn(toast, 'showToast')
const said = () => messages.mock.calls.map(([message]) => message)
const pressToast = async () => {
  messages.mock.lastCall![1]!.run()
  await settled()
}
const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => from + i)
const why: Reason[] = [{ kind: 'sameArtist', name: 'Alex' }, { kind: 'years' }]
let one: Setup

/** As the server picks, from songs in the order of their ids, each with a reason. */
const from = (matches: number[], artists = 'off') => ({ count, seeds, upcoming, recent }: NextBody) => {
  const out = new Set([...seeds!, ...upcoming, ...recent])
  const trackIds = matches.filter((id) => !out.has(id)).slice(0, count)
  return { trackIds, reasons: Object.fromEntries(trackIds.map((id) => [id, why])), artists }
}

function make(matches = range(100, 1000)) {
  one = setup()
  for (let id = 41; id <= 1000; id++) one.library.set(id, track(id))
  one.picks.next = from(matches)
  return one
}
const working = () => one.player.working.value
const ids = () => working().rows.map((row) => row.trackId)
const keyOf = (id: number) => working().rows.find((row) => row.trackId === id)!.key
const skipped = () => working().dynamic?.similar?.skipped
const heard = async () => {
  await settled()
  await one.audio.ready(200)
  await settled()
}
async function next() {
  one.player.next()
  await heard()
}
async function finish() {
  one.audio.finish()
  await heard()
}
const added = vi.fn<(keys: string[]) => void>()
async function add() {
  one.player.addSimilar(added)
  await settled()
}
async function keep() {
  one.player.keepSimilar()
  await settled()
}
function holdPicks() {
  const waiting: ((value?: unknown) => Promise<void>)[] = []
  const usual = one.picks.next
  one.picks.next = (body) =>
    new Promise((resolve) => {
      waiting.push(async (value = usual(body)) => {
        resolve(value)
        await settled()
      })
    })
  return { waiting, release: () => (one.picks.next = usual) }
}

beforeEach(() => {
  vi.useFakeTimers()
  messages.mockClear()
  added.mockClear()
})
afterEach(() => {
  one.player.dispose()
  resetPlayer()
  vi.useRealTimers()
})

describe('Add similar songs', () => {
  test('adds 15 to the end with their reasons, says which rows they are, and is one step to undo', async () => {
    const { playing, calls, asked, current } = make()
    await playing(1, 2, 2, 3)
    await add()
    expect(calls.find(({ path }) => path === '/api/similar/next')).toMatchObject({ method: 'POST', profileId: 1 })
    expect(asked()).toEqual([{ count: 15, seeds: [1, 2, 3], upcoming: [1, 2, 3], recent: [], skipped: [] }])
    expect(ids()).toEqual([1, 2, 2, 3, ...range(100, 114)])
    expect(working().rows[4]).toMatchObject({ trackId: 100, why })
    expect(added).toHaveBeenCalledExactlyOnceWith(working().rows.slice(4).map((row) => row.key))
    expect([current(), working().dynamic]).toEqual([1, null])
    expect(said()).toEqual(['Added 15 similar songs'])
    await pressToast()
    expect(ids()).toEqual([1, 2, 2, 3])
  })

  test('again, it asks for others, and not for those that were taken out', async () => {
    const { list, player, asked } = make()
    await list(1)
    await add()
    player.dispatch({ type: 'remove', keys: [keyOf(100), keyOf(101)] })
    await add()
    expect(asked()[1]).toMatchObject({ seeds: [1, ...range(102, 114)], recent: range(100, 114) })
    expect(ids()).toEqual([1, ...range(102, 129)])
    commands.current.replace([2])
    await add()
    expect(asked()[2]).toMatchObject({ seeds: [2], recent: [] })
  })

  test('says so when fewer fit, or none', async () => {
    const { list } = make([100])
    await list(1)
    await add()
    await add()
    expect(ids()).toEqual([1, 100])
    expect(said()).toEqual(['Added 1 similar song. No other song fits.', 'No other song fits this playlist.'])
    expect(added).toHaveBeenCalledOnce()
  })

  test('the song before the new ones comes last, also while it plays', async () => {
    const { playing, player, asked } = make()
    await playing(3, 1, 2, 3)
    player.playRow(one.key(3))
    await heard()
    await add()
    expect(asked()[0]!.upcoming).toEqual([1, 2, 3])
  })

  test('a list too long to send: 500 even starting songs, the end of the list, and no song twice', async () => {
    const { player, asked } = make(range(1, 5000))
    await settled()
    commands.current.replace([...range(1, 2999), 4000])
    player.playRow(one.key(0))
    await heard()
    await add()
    const [body] = asked()
    expect(body!.count).toBe(50)
    expect(body!.seeds).toHaveLength(500)
    // The song that plays, and the last ones.
    expect(body!.upcoming).toEqual([1, ...range(2002, 2999), 4000])
    // The server offers songs of the list that it was not told about.
    expect(ids()).toHaveLength(3000)
    one.picks.next = () => ({ trackIds: [2, 4, ...range(3001, 3048)], reasons: {}, artists: 'off' })
    await add()
    expect(ids().slice(3000)).toEqual(range(3001, 3015))
  })

  test('to an endless list it adds what that has not had lately, and the list goes on', async () => {
    const { list, asked } = make()
    await list(1, 2)
    await keep()
    await add()
    expect(asked()[1]).toMatchObject({ count: 15, seeds: [1, 2, ...range(100, 112)], recent: range(100, 112) })
    expect(ids()).toEqual([1, 2, ...range(100, 127)])
    expect(working().dynamic!.similar!.seeds).toEqual([1, 2])
  })

  test('a failure says why, and Retry asks again', async () => {
    const { list } = make()
    await list(1)
    const usual = one.picks.next
    one.picks.next = errors.network
    await add()
    expect(one.player.findingSimilar.value).toBe(false)
    expect(said()).toEqual(['No similar songs could be picked. The server cannot be reached'])
    one.picks.next = usual
    await pressToast()
    expect(ids()).toHaveLength(16)
    expect(added).toHaveBeenCalledOnce()
  })

  test('nothing is asked in an empty list, or twice at once', async () => {
    const { list, asked, player } = make()
    await add()
    await keep()
    expect(asked()).toEqual([])
    await list(1)
    const { waiting } = holdPicks()
    await add()
    await add()
    await keep()
    expect(asked()).toHaveLength(1)
    expect(player.findingSimilar.value).toBe(true)
    await waiting[0]!()
    expect(player.findingSimilar.value).toBe(false)
  })

  test.each<[string, () => unknown]>([
    ['another playlist', () => commands.current.replace([20, 21])],
    ['Clear', () => one.player.dispatch({ type: 'clear' })],
    ['an endless playlist', () => commands.current.playEndlessly!(3, 'Any', range(20, 36))],
    ['Undo, back to another playlist', () => one.player.undo()],
    ['another profile', () => (profileId.value = 2)],
  ])('an answer after %s is dropped', async (_name, change) => {
    const { list, player } = make()
    await list(9)
    commands.current.replace([1, 2])
    for (const ask of [add, keep]) {
      const { waiting, release } = holdPicks()
      await ask()
      change()
      await settled()
      const before = ids()
      expect(player.findingSimilar.value).toBe(false)
      await waiting[0]!({ trackIds: [777], reasons: {}, artists: 'off' })
      expect(ids()).toEqual(before)
      expect(messages).not.toHaveBeenCalled()
      release()
      if (profileId.value !== 1) break
      commands.current.replace([9])
      commands.current.replace([1, 2])
    }
    expect(added).not.toHaveBeenCalled()
  })

  test('an edit of the same list while it is on its way does not matter', async () => {
    const { list, player } = make()
    await list(1, 2, 3)
    const { waiting } = holdPicks()
    await add()
    player.dispatch({ type: 'remove', keys: [keyOf(2)] })
    player.undo()
    player.dispatch({ type: 'append', trackIds: [100] })
    await waiting[0]!()
    expect(ids()).toEqual([1, 2, 3, 100, ...range(101, 114)])
  })
})

describe('Keep playing similar songs', () => {
  test('keeps the rows and the song, and tops up as the smart ones do, with the same starting songs', async () => {
    const { asked, current } = make()
    await settled()
    commands.current.replace([1, 2, 3], { playlistId: 7, name: 'Road trip', revision: 1 })
    one.player.playRow(one.key(0))
    await heard()
    await keep()
    expect(asked()).toEqual([{ count: 13, seeds: [1, 2, 3], upcoming: [1, 2, 3], recent: [], skipped: [] }])
    expect(ids()).toEqual([1, 2, 3, ...range(100, 112)])
    expect(current()).toBe(1)
    expect(working().dynamic).toMatchObject({ name: 'Road trip', playlistId: null })
    expect(said()).toEqual(['Similar songs follow from now on'])
    await finish()
    expect(asked()[1]).toEqual({
      count: 1, seeds: [1, 2, 3], upcoming: [2, 3, ...range(100, 112)], recent: range(100, 112), skipped: [],
    })
    expect(working().rows.at(-1)).toMatchObject({ trackId: 113, why })
    await pressToast()
    expect(ids()).toEqual([1, 2, 3])
    expect(working().dynamic).toBeNull()
  })

  test('with enough songs to come it asks for one, to know that something fits', async () => {
    const { playing, asked } = make()
    await playing(...range(1, 30))
    await keep()
    expect(asked()).toMatchObject([{ count: 1 }])
    expect(ids()).toEqual([...range(1, 30), 100])
  })

  test('a shuffled list: the songs before the new ones are the last ones to play', async () => {
    const { playing, player, asked } = make()
    await playing(...range(1, 20))
    player.dispatch({ type: 'setShuffle', shuffle: 'tracks' })
    const order = working().order.map((key) => working().rows.find((row) => row.key === key)!.trackId)
    await keep()
    expect(asked()[0]).toMatchObject({ count: 1, seeds: range(1, 20), upcoming: order })
    expect(ids()).toEqual([...order, 100])
  })

  test('without a song that fits, the list stays as it is', async () => {
    const { list } = make([])
    await list(1)
    await keep()
    expect(ids()).toEqual([1])
    expect(working().dynamic).toBeNull()
    expect(said()).toEqual(['No other song fits this playlist.'])
  })

  test('does nothing while the list is endless already', async () => {
    const { list, asked } = make()
    await list(1)
    await keep()
    await keep()
    expect(asked()).toHaveLength(1)
  })

  test('Refill asks with the starting songs, and says when nothing fits', async () => {
    const { playing, player, asked } = make()
    await playing(1, 2)
    await keep()
    player.refill()
    await settled()
    expect(asked()[1]).toEqual({ count: 15, seeds: [1, 2], upcoming: [1], recent: range(100, 113), skipped: [] })
    expect(ids()).toEqual([1, ...range(114, 128)])
    one.picks.next = from([])
    player.refill()
    await settled()
    expect(said().at(-1)).toBe('No other song fits this playlist.')
  })

  test('a failed top-up is asked for again at the next song, also after a 404', async () => {
    const { playing, asked } = make()
    await playing(1, 2)
    await keep()
    const usual = one.picks.next
    for (const error of [errors.network, errors.missing]) {
      one.picks.next = error
      await next()
      expect(working().dynamic).not.toBeNull()
    }
    one.picks.next = usual
    messages.mockClear()
    await next()
    expect(asked()).toHaveLength(4)
    expect(ids()).toHaveLength(5 + 1 + 13)
    expect(messages).not.toHaveBeenCalled()
  })

  test.each<[string, () => void]>([
    ['Stop adding', () => one.player.dispatch({ type: 'stopDynamic' })],
    ['Go back', () => commands.current.goBack!()],
    ['a smart playlist', () => commands.current.playEndlessly!(3, 'Any', range(20, 36))],
    ['another list of similar songs', () => {
      one.player.dispatch({ type: 'startSimilar', name: '', picks: range(500, 515).map((trackId) => ({ trackId })) })
    }],
  ])('a top-up and an addition that come after %s are dropped', async (_name, end) => {
    const { playing } = make()
    await playing(1, 2)
    await keep()
    const { waiting } = holdPicks()
    await next()
    await add()
    expect(waiting).toHaveLength(2)
    end()
    await settled()
    const before = ids()
    messages.mockClear()
    for (const answer of waiting.slice(0, 2)) await answer({ trackIds: [777], reasons: {}, artists: 'off' })
    expect(ids()).toEqual(before)
    expect(messages).not.toHaveBeenCalled()
    expect(added).not.toHaveBeenCalled()
  })

  test('Undo, back to the list of similar songs before, drops the answer for the later one', async () => {
    const { list, player, asked } = make([100])
    await list(1, 2)
    await keep()
    expect(ids()).toEqual([1, 2, 100])
    const { waiting } = holdPicks()
    player.dispatch({ type: 'startSimilar', name: '', picks: [{ trackId: 500 }] })
    await settled()
    const before = asked().length
    player.undo()
    await settled()
    expect(asked()).toHaveLength(before + 1)
    await waiting[0]!({ trackIds: [777], reasons: {}, artists: 'off' })
    expect(ids()).toEqual([1, 2, 100])
    await waiting[1]!({ trackIds: [101], reasons: {}, artists: 'off' })
    expect(ids()).toEqual([1, 2, 100, 101])
  })
})

describe('a skip', () => {
  /** Songs 1 and 2, and then 100 and on, with song `playing` heard. */
  async function start(playing: number) {
    make()
    await one.playing(1, 2)
    await keep()
    while (one.current() !== playing) await finish()
  }

  test('Next on a song that fig picked counts, and the top-up says so', async () => {
    await start(100)
    await one.hear(3)
    await next()
    expect(skipped()).toEqual([100])
    expect(one.asked().at(-1)!.skipped).toEqual([100])
    await next()
    expect(skipped()).toEqual([100, 101])
  })

  test('undo keeps it', async () => {
    await start(100)
    await next()
    one.player.dispatch({ type: 'append', trackIds: [30] })
    one.player.undo()
    expect(skipped()).toEqual([100])
  })

  test('not on a starting song, or one added by hand', async () => {
    await start(1)
    await next()
    expect(one.current()).toBe(2)
    one.player.dispatch({ type: 'insertAfterCurrent', trackIds: [30] })
    await next()
    expect(one.current()).toBe(30)
    await next()
    expect(one.current()).toBe(100)
    expect(skipped()).toEqual([])
  })

  test('not when Add similar songs added it', async () => {
    await start(1)
    await add()
    expect(ids()).toContain(120)
    one.player.playRow(keyOf(120))
    await heard()
    await next()
    expect(skipped()).toEqual([])
  })

  test('not when the song ends, was heard for long enough to count as played, or gives way to a tapped one', async () => {
    await start(100)
    await finish()
    await one.hear(110)
    await next()
    one.player.playRow(keyOf(105))
    await heard()
    one.player.previous()
    await heard()
    expect(skipped()).toEqual([])
  })

  test('a song passed with Next before it was heard counts, but not one that Previous takes back', async () => {
    await start(100)
    one.hold(101)
    one.player.next()
    await settled()
    one.player.previous()
    await settled()
    expect(one.current()).toBe(100)
    expect(skipped()).toEqual([])
    one.player.next()
    await settled()
    await next()
    expect(one.current()).toBe(102)
    expect(skipped()!.sort()).toEqual([100, 101])
  })

  test.each([
    ['is missing', errors.missing()],
    ['cannot be converted', { status: 'error' }],
  ])('a song passed over because it %s does not count, and the one before it does', async (_name, answer) => {
    await start(100)
    one.prepares.set(101, answer)
    await next()
    await heard()
    expect(one.current()).toBe(102)
    expect(skipped()).toEqual([100])
  })

  test('a song passed over by itself does not count, nor does the one before it', async () => {
    await start(2)
    one.prepares.set(101, errors.missing())
    await finish()
    expect(one.current()).toBe(100)
    await finish()
    await heard()
    expect(one.current()).toBe(102)
    expect(skipped()).toEqual([])
  })

  test('Next on a song that the browser could not decode does not count', async () => {
    await start(100)
    one.hold(100)
    one.audio.fail(3) // MEDIA_ERR_DECODE
    await settled()
    expect(one.engine.state.value.status).toBe('failed')
    await next()
    expect(one.current()).toBe(101)
    expect(skipped()).toEqual([])
  })

  test('Next on a song that could not be had does not count', async () => {
    await start(1)
    one.prepares.set(100, errors.network())
    one.player.playRow(keyOf(100))
    await vi.advanceTimersByTimeAsync(500)
    expect(one.player.shown.value).toMatchObject({ trackId: 100, status: 'loading' })
    expect(one.player.shown.value!.message).not.toBeNull()
    await next()
    expect(one.current()).toBe(2)
    expect(skipped()).toEqual([])
  })
})

describe('what the answer says about similar artists', () => {
  test.each(['on', 'looking', 'off', 'disabled'])('%s is known until the list is another one', async (state) => {
    const { list, player } = make()
    one.picks.next = from(range(100, 1000), state)
    await list(1)
    expect(player.similarArtists.value).toBeNull()
    await add()
    expect(player.similarArtists.value).toBe(state)
    await keep()
    expect(player.similarArtists.value).toBe(state)
    player.dispatch({ type: 'clear' })
    expect(player.similarArtists.value).toBeNull()
  })

  test('is kept when nothing fits, and anything else is no state', async () => {
    const { list, player } = make([])
    await list(1)
    await add()
    expect(player.similarArtists.value).toBe('off')
    one.picks.next = from([], 'maybe')
    await add()
    expect(player.similarArtists.value).toBeNull()
  })
})

test('a damaged reason is left out, and the song stays', async () => {
  const { list } = make()
  await list(1)
  one.picks.next = () => ({ trackIds: [100, 101], reasons: { 100: [{ kind: 'genre' }], 101: why }, artists: 'off' })
  await add()
  expect(working().rows.slice(1)).toEqual([
    { key: keyOf(100), trackId: 100 },
    { key: keyOf(101), trackId: 101, why },
  ])
  one.picks.next = () => ({ trackIds: 'none' })
  await add()
  expect(said().at(-1)).toMatch(/^No similar songs could be picked\./)
})
