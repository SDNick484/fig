import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { loginNeeded, profileId } from '../api/client'
import { track } from '../playlist/fixtures'
import * as toast from '../ui/Toast'
import { commands } from './commands'
import { settled } from './fakeAudio'
import type { Saved } from './saved'
import { errors, resetPlayer, setup, type NextBody, type Setup } from './testPlayer'

const messages = vi.spyOn(toast, 'showToast')
const said = () => messages.mock.calls.map(([message]) => message)
/** Presses the button in the last message. */
const pressToast = () => messages.mock.lastCall![1]!.run()
const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => from + i)
let one: Setup

/** As the server picks, from songs in the order of their ids. */
const from = (matches: number[]) => ({ count, upcoming, recent }: NextBody) => {
  const fresh = matches.filter((id) => !upcoming.includes(id) && !recent.includes(id))
  const again = recent.filter((id) => !upcoming.includes(id) && matches.includes(id))
  return { trackIds: [...fresh, ...again].slice(0, count) }
}

function make(matches = range(1, 1000), options?: Parameters<typeof setup>[0]) {
  one = setup(options)
  for (let id = 41; id <= 1000; id++) one.library.set(id, track(id))
  one.picks.next = from(matches)
  return one
}
const working = () => one.player.working.value
const ids = () => working().rows.map((row) => row.trackId)
const keyOf = (id: number) => working().rows.find((row) => row.trackId === id)!.key
const heard = async () => {
  await settled()
  await one.audio.ready(200)
  await settled()
}
/** What the menu of a smart playlist does. */
async function endless(first = range(1, 16), name = 'Never played', id = 3) {
  commands.current.playEndlessly!(id, name, first)
  await heard()
}
async function next() {
  one.player.next()
  await heard()
}
async function finish() {
  one.audio.finish()
  await heard()
}
/** Answers to the requests for songs that the test gives when it wants. */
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
})
afterEach(() => {
  one.player.dispose()
  resetPlayer()
  vi.useRealTimers()
})

describe('starting', () => {
  test('plays the first song, and asks for nothing while 15 are upcoming', async () => {
    const { playing, current, unlock, asked } = make()
    await playing(38, 39)
    unlock.mockClear()
    commands.current.unlock!()
    expect(unlock).toHaveBeenCalledOnce()
    await endless()
    expect(current()).toBe(1)
    expect(one.source()).toBe('/api/stream/1/original')
    expect(working().dynamic).toMatchObject({ playlistId: 3, name: 'Never played' })
    expect(working().dynamic!.before!.rows).toHaveLength(2)
    expect(asked()).toEqual([])
  })

  test('without songs nothing is replaced', async () => {
    const { playing } = make()
    await playing(38)
    await endless([])
    expect(ids()).toEqual([38])
    expect(working().dynamic).toBeNull()
  })
})

describe('the top-up', () => {
  test('comes each time a song starts, with what is upcoming and what was added', async () => {
    const { asked, current } = make()
    await endless()
    await finish()
    expect(current()).toBe(2)
    expect(asked()).toEqual([{ count: 1, upcoming: range(2, 16), recent: range(1, 16) }])
    expect(ids()).toEqual(range(1, 17))
    for (let i = 0; i < 6; i++) await next()
    expect(current()).toBe(8)
    expect(ids()).toEqual(range(3, 23))
    expect(asked().at(-1)).toMatchObject({ count: 1, upcoming: range(8, 22) })
  })

  test('comes after a removal, and is no step to undo', async () => {
    const { player, asked } = make()
    await endless()
    player.dispatch({ type: 'remove', keys: [keyOf(5), keyOf(6)] })
    await settled()
    expect(asked()).toMatchObject([{ count: 2 }])
    expect(ids()).toEqual([1, 2, 3, 4, ...range(7, 18)])
    player.undo()
    await settled()
    expect(ids()).toEqual(range(1, 16))
    expect(working().dynamic!.recent).toEqual(range(1, 16))
  })

  test('is one request at a time, and asks again for what is missing by then', async () => {
    const { asked } = make()
    await endless()
    const { waiting } = holdPicks()
    await next()
    await next()
    await next()
    expect(asked()).toHaveLength(1)
    await waiting[0]!()
    expect(ids()).toEqual(range(1, 17))
    expect(asked()).toHaveLength(2)
    expect(asked()[1]).toMatchObject({ count: 2 })
    await waiting[1]!()
    expect(ids()).toEqual(range(1, 19))
    expect(asked()).toHaveLength(2)
  })

  test('adds no more than is missing when the answer comes', async () => {
    const { player } = make()
    await endless()
    const { waiting } = holdPicks()
    await next()
    player.dispatch({ type: 'append', trackIds: [900, 901] })
    await waiting[0]!()
    expect(ids()).toEqual([...range(1, 16), 900, 901])
  })

  test('a short answer is not asked about again until the next song', async () => {
    const { asked } = make([1, 2, 3])
    await endless([1, 2, 3])
    expect(asked()).toEqual([{ count: 13, upcoming: [1, 2, 3], recent: [1, 2, 3] }])
    await finish()
    expect(asked()).toHaveLength(2)
    expect(ids()).toEqual([1, 2, 3, 1])
    await finish()
    expect(ids()).toEqual([1, 2, 3, 1, 2])
  })

  test('with a single match it ends after that song, and the list says so', async () => {
    const { player, asked } = make([7])
    await endless([7])
    expect(player.ranOut.value).toBe(true)
    await finish()
    expect(player.playing.value).toBe(false)
    expect(ids()).toEqual([7])
    expect(asked()).toHaveLength(1)
    expect(working().dynamic).not.toBeNull()
  })

  test('leaves out the song that is heard after its row was removed', async () => {
    // Three matches, so that the first would come right back.
    const { player, asked } = make([1, 2, 3])
    await endless([1, 2, 3])
    player.dispatch({ type: 'remove', keys: [keyOf(1)] })
    await settled()
    expect(player.shown.value).toMatchObject({ trackId: 1, status: 'playing' })
    expect(asked().at(-1)).toMatchObject({ upcoming: [1, 2, 3] })
    expect(ids()).toEqual([2, 3])
  })

  test('playback does not wait for it', async () => {
    const { current, player } = make()
    await endless()
    holdPicks()
    for (let i = 0; i < 4; i++) await finish()
    expect(current()).toBe(5)
    expect(player.playing.value).toBe(true)
  })
})

describe('a late answer', () => {
  test.each([
    ['Stop adding', () => one.player.dispatch({ type: 'stopDynamic' }), range(1, 16)],
    ['Clear', () => one.player.dispatch({ type: 'clear' }), []],
    ['Replace', () => commands.current.replace([20, 21]), [20, 21]],
    ['Go back', () => commands.current.goBack!(), [38, 39]],
  ])('is dropped after %s', async (_name, end, left) => {
    const { playing } = make()
    await playing(38, 39)
    await endless()
    const { waiting } = holdPicks()
    await next()
    end()
    await heard()
    await waiting[0]!({ trackIds: [777] })
    expect(ids()).toEqual(left)
    expect(messages).not.toHaveBeenCalled()
  })

  test.each([
    ['another one is started', 'Other', 4],
    ['the same one is started again', 'Never played', 3],
  ])('is dropped when %s, which then asks for itself', async (_name, name, id) => {
    const { asked } = make()
    await endless()
    const { waiting } = holdPicks()
    await next()
    await endless(range(100, 109), name, id)
    await waiting[0]!({ trackIds: [777] })
    expect(asked()).toHaveLength(2)
    expect(ids()).toEqual(range(100, 109))
    await waiting[1]!({ trackIds: range(110, 115) })
    expect(ids()).toEqual(range(100, 115))
  })

  test('that the smart playlist is gone means nothing after the list has ended', async () => {
    const { player } = make()
    await endless()
    const { waiting } = holdPicks()
    await next()
    player.dispatch({ type: 'stopDynamic' })
    await waiting[0]!(errors.missing())
    expect(messages).not.toHaveBeenCalled()
  })

  test('is dropped after Clear and Undo, which ask again', async () => {
    const { player, asked } = make()
    await endless()
    const { waiting } = holdPicks()
    await next()
    player.dispatch({ type: 'clear' })
    player.undo()
    await settled()
    expect(asked()).toHaveLength(2)
    await waiting[0]!({ trackIds: [777] })
    await waiting[1]!()
    expect(ids()).toEqual(range(1, 17))
  })
})

describe('when the server does not answer', () => {
  test('it says nothing, and asks again at the next song', async () => {
    const { asked } = make()
    await endless()
    const usual = one.picks.next
    one.picks.next = errors.network
    await next()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(asked()).toHaveLength(1)
    one.picks.next = usual
    await next()
    expect(asked()).toHaveLength(2)
    expect(ids()).toEqual(range(1, 18))
    expect(messages).not.toHaveBeenCalled()
  })

  test.each([
    ['the browser is online again', () => one.page.window.dispatchEvent(new Event('online'))],
    ['someone has signed in again', () => (loginNeeded.value = false)],
  ])('it asks again when %s', async (_name, back) => {
    const { asked } = make()
    await endless()
    const usual = one.picks.next
    one.picks.next = errors.login
    await next()
    one.picks.next = usual
    back()
    await settled()
    expect(asked()).toHaveLength(2)
    expect(ids()).toEqual(range(1, 17))
    back()
    await settled()
    expect(asked()).toHaveLength(2)
  })

  test('an answer that makes no sense is a failure', async () => {
    make()
    await endless()
    one.picks.next = () => ({ trackIds: ['x'] })
    await next()
    expect(ids()).toEqual(range(1, 16))
    expect(messages).not.toHaveBeenCalled()
  })

  test('404 acts as Stop adding, and says that the smart playlist is gone', async () => {
    const { player, asked } = make()
    await endless()
    one.picks.next = errors.missing
    await next()
    expect(working().dynamic).toBeNull()
    expect(ids()).toEqual(range(1, 16))
    expect(player.playing.value).toBe(true)
    expect(said()).toEqual(['Never played is gone, so no more songs are added. The ones here stay.'])
    await next()
    expect(asked()).toHaveLength(1)
  })
})

describe('Refill', () => {
  test('sends only the song that plays, and replaces the upcoming ones', async () => {
    const { player, asked, current } = make()
    await endless()
    await next()
    player.refill()
    expect(player.refilling.value).toBe(true)
    player.refill()
    await settled()
    expect(player.refilling.value).toBe(false)
    expect(asked().slice(1)).toEqual([{ count: 15, upcoming: [2], recent: range(1, 17) }])
    expect(ids()).toEqual([1, 2, ...range(18, 32)])
    expect(current()).toBe(2)
    expect(said()).toEqual(['Refilled the playlist'])
    pressToast()
    await settled()
    expect(ids()).toEqual(range(1, 17))
  })

  test('takes the place of a top-up on its way', async () => {
    const { player } = make()
    await endless()
    const { waiting } = holdPicks()
    await next()
    player.refill()
    await settled()
    await waiting[1]!({ trackIds: range(50, 64) })
    await waiting[0]!({ trackIds: [777] })
    expect(ids()).toEqual([1, 2, ...range(50, 64)])
  })

  test('says when there is nothing else, and when it did not work', async () => {
    const { player } = make([1])
    await endless([1])
    player.dispatch({ type: 'append', trackIds: [30] })
    player.refill()
    await settled()
    expect(ids()).toEqual([1, 30])
    expect(said()).toEqual(['No other song matches Never played'])
    one.picks.next = errors.network
    player.refill()
    await settled()
    expect(said().at(-1)).toBe('The playlist could not be refilled. The server cannot be reached')
    one.picks.next = () => ({ trackIds: [31] })
    pressToast()
    await settled()
    expect(ids()).toEqual([1, 31])
  })

  test('leaves a tapped song that is on its way', async () => {
    const { player, hold, current } = make()
    await endless()
    const ready = hold(9)
    player.playRow(keyOf(9))
    player.refill()
    await settled()
    expect(ids()).toEqual([1, 9, ...range(17, 31)])
    await ready()
    expect(current()).toBe(9)
  })
})

test('a tap on the oldest played song wins, though the current one ends first', async () => {
  const { player, hold, current } = make()
  await endless()
  for (let i = 0; i < 5; i++) await next()
  expect(ids()[0]).toBe(1)
  const ready = hold(1)
  player.playRow(keyOf(1))
  await finish()
  expect(current()).toBe(7)
  expect(player.shown.value).toMatchObject({ trackId: 1, status: 'loading' })
  await ready()
  await heard()
  expect(current()).toBe(1)
  expect(player.shown.value).toMatchObject({ trackId: 1, status: 'playing' })
  expect(ids().slice(0, 7)).toEqual([3, 4, 5, 6, 7, 1, 8])
})

describe('Go back', () => {
  test('while music plays: the song plays on, then the list goes on after the row where it was', async () => {
    const { list, player, audio, current } = make()
    await list(31, 32, 33, 34)
    player.dispatch({ type: 'setRepeat', repeat: 'playlist' })
    player.playRow(keyOf(32))
    await heard()
    await endless()
    player.dispatch({ type: 'goBack' })
    expect(ids()).toEqual([31, 32, 33, 34])
    expect(working()).toMatchObject({ dynamic: null, repeat: 'playlist', current: null })
    expect(player.shown.value).toMatchObject({ trackId: 1, status: 'playing' })
    expect(audio.paused).toBe(false)
    await finish()
    expect(current()).toBe(33)
    player.previous()
    await heard()
    expect(current()).toBe(32)
  })

  test('while paused: its own row is there again, and Play plays that', async () => {
    const { list, player, audio, current } = make()
    await list(31, 32, 33)
    player.playRow(keyOf(32))
    await heard()
    await endless()
    player.seek(90_000)
    player.pause()
    player.dispatch({ type: 'goBack' })
    expect(player.shown.value).toMatchObject({ trackId: 32, status: 'paused' })
    expect(player.position.value.positionMs).toBe(0)
    player.play()
    await heard()
    expect(current()).toBe(32)
    expect(audio.src).toBe('/api/stream/32/original')
  })

  test('before the first song is there: the song from before plays on as the current one', async () => {
    const { playing, player, hold, current } = make()
    await playing(38, 39)
    const ready = hold(1)
    commands.current.playEndlessly!(3, 'Never played', range(1, 16))
    commands.current.goBack!()
    await ready()
    expect(current()).toBe(38)
    expect(player.shown.value).toMatchObject({ trackId: 38, status: 'playing' })
  })

  test('can be undone, and does nothing in a normal list', async () => {
    const { playing, player, current } = make()
    await playing(38)
    commands.current.goBack!()
    expect(ids()).toEqual([38])
    await endless()
    player.dispatch({ type: 'goBack' })
    player.undo()
    await settled()
    expect(ids()).toEqual(range(1, 16))
    expect(current()).toBe(1)
    expect(working().dynamic).not.toBeNull()
  })
})

describe('undo', () => {
  test('ends at a song change', async () => {
    const { player } = make()
    await endless()
    player.dispatch({ type: 'remove', keys: [keyOf(9)] })
    player.offerUndo('Removed 1 track')
    await next()
    pressToast()
    expect(said().at(-1)).toBe('The playlist has changed since, so nothing was undone.')
    player.undo()
    expect(ids()).not.toContain(9)
    player.dispatch({ type: 'remove', keys: [keyOf(10)] })
    await finish()
    player.undo()
    expect(ids()).not.toContain(10)
  })

  test('right after Clear brings the endless list back, still endless', async () => {
    const { player, asked } = make()
    await endless()
    player.dispatch({ type: 'clear' })
    expect(working().dynamic).toBeNull()
    player.undo()
    expect(ids()).toEqual(range(1, 16))
    await finish()
    expect(asked()).toHaveLength(1)
    expect(ids()).toEqual(range(1, 17))
  })

  test('of Stop adding fills the list again', async () => {
    const { player } = make()
    await endless()
    player.dispatch({ type: 'stopDynamic' })
    await next()
    player.undo()
    await settled()
    expect(ids()).toEqual(range(1, 17))
  })
})

describe('coming back', () => {
  test('a reload in the middle of a top-up: a short list is filled at once', async () => {
    const { playing, storage, states, player } = make()
    await playing(38, 39)
    await endless()
    const { waiting } = holdPicks()
    await next()
    player.pause()
    player.dispose()
    await waiting[0]!()
    profileId.value = null
    const { asked, current } = make(undefined, { storage, states })
    await settled()
    expect(current()).toBe(2)
    expect(asked()).toEqual([{ count: 1, upcoming: range(2, 16), recent: range(1, 16) }])
    expect(ids()).toEqual(range(1, 17))
    expect(one.player.playing.value).toBe(false)
    commands.current.goBack!()
    expect(ids()).toEqual([38, 39])
  })

  test('another profile in the middle of a top-up gets nothing, and the first one asks again', async () => {
    const { calls } = make()
    await endless()
    const { waiting, release } = holdPicks()
    await next()
    profileId.value = 2
    await settled()
    one.player.dispatch({ type: 'append', trackIds: [30] })
    await waiting[0]!()
    expect(ids()).toEqual([30])
    release()
    profileId.value = 1
    await settled()
    expect(ids()).toEqual(range(1, 17))
    const by = calls.filter(({ path }) => path === '/api/smart/3/next').map((call) => call.profileId)
    expect(by).toEqual([1, 1])
  })

  test('an answer for one profile does not reach the endless list of another', async () => {
    make()
    const usual = one.picks.next
    profileId.value = 2
    await settled()
    one.picks.next = () => ({ trackIds: [] })
    await endless([500, 501], 'Theirs', 3)
    one.picks.next = usual
    profileId.value = 1
    await settled()
    await endless()
    const { waiting } = holdPicks()
    await next()
    profileId.value = 2
    await settled()
    await waiting[0]!({ trackIds: [777] })
    expect(ids()).toEqual([500, 501])
  })

  const MOST_BYTES = 1024 * 1024
  const onServer = () => (one.states.get(1) as { state: { data: Saved } }).state.data.working
  const size = () => new TextEncoder().encode(JSON.stringify(one.states.get(1))).length

  test('5,000 rows of the replaced playlist fit on the server', async () => {
    const { page, storage } = make()
    commands.current.replace(range(100_001, 105_000), { playlistId: 5, name: 'All', revision: 1 })
    await endless()
    page.setVisibility('hidden')
    await settled()
    expect(size()).toBeLessThan(MOST_BYTES)
    expect(onServer().dynamic!.before!.rows).toHaveLength(5000)
    expect(storage.getItem('fig.state.1')).toContain('"All"')
  })

  test('a replaced playlist that is too large is left out of the copy on the server only', async () => {
    const { page, storage } = make()
    commands.current.replace(range(100_001, 125_000), { playlistId: 5, name: 'All', revision: 1 })
    await endless()
    page.setVisibility('hidden')
    await settled()
    expect(size()).toBeLessThan(MOST_BYTES)
    expect(onServer().dynamic).toMatchObject({ playlistId: 3, before: null })
    expect(onServer().rows).toHaveLength(16)
    const local = JSON.parse(storage.getItem('fig.state.1')!) as { data: Saved }
    expect(local.data.working.dynamic!.before!.rows).toHaveLength(25_000)
  })
})
