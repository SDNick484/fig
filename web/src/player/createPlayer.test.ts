import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { loginNeeded, profileId } from '../api/client'
import { statsChanged } from '../context/music/refresh'
import { track } from '../playlist/fixtures'
import * as toast from '../ui/Toast'
import { commands, deviceSettings, nowPlaying } from './commands'
import { MEDIA_ERROR, settled } from './fakeAudio'
import { parseSaved } from './saved'
import { errors, ready, resetPlayer, setup, type Setup } from './testPlayer'

let one: Setup
const START = new Date('2026-03-01T12:00:00Z').getTime()
const make = (options?: Parameters<typeof setup>[0]) => (one = setup(options))
const messages = vi.spyOn(toast, 'showToast')
const said = () => messages.mock.calls.map(([message]) => message)

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(START)
  messages.mockClear()
})
afterEach(() => {
  one.player.dispose()
  resetPlayer()
  vi.useRealTimers()
})

/** A profile's state as an earlier visit left it. */
async function leave(ids: number[], positionMs: number, profile = 1) {
  const before = make({ profile })
  await before.playing(...ids)
  before.player.seek(positionMs)
  before.player.pause()
  before.page.setVisibility('hidden')
  before.player.dispose()
  const { storage, states } = before
  await settled()
  profileId.value = null
  return { storage, states }
}

describe('a row chosen by hand', () => {
  test('is prepared, loaded, and becomes the current one', async () => {
    const { player, audio, playing, bodies, current } = make()
    await playing(1, 2)
    expect(bodies(1)[0]).toEqual({ playable: ['mp3', 'flac'], quality: 'auto', next: false })
    expect(audio.src).toBe('/api/stream/1/original')
    expect(current()).toBe(1)
    expect(player.shown.value).toEqual({ trackId: 1, status: 'playing', message: null })
    expect(nowPlaying.value).toMatchObject({ trackId: 1, playing: true })
  })

  test('two quick taps play the second, even if the first is ready later', async () => {
    const { player, playing, hold, key, source, current, audio } = make()
    await playing(1, 2, 3, 4)
    const [second, third] = [hold(3), hold(4)]
    player.playRow(key(2))
    player.playRow(key(3))
    expect(player.shown.value).toMatchObject({ trackId: 4, status: 'loading' })
    await third()
    expect(source()).toBe('/api/stream/4/original')
    const loads = audio.loads.length
    await second()
    expect(audio.loads).toHaveLength(loads)
    expect(current()).toBe(4)
  })

  test('two quick taps, the first still being converted: it is not asked about again', async () => {
    const { player, playing, prepares, key, bodies, source } = make()
    await playing(1, 2, 3, 4)
    prepares.set(3, { status: 'pending', retryAfterMs: 500 })
    player.playRow(key(2))
    await vi.advanceTimersByTimeAsync(1200)
    expect(bodies(3)).toHaveLength(3)
    player.playRow(key(3))
    await vi.advanceTimersByTimeAsync(5000)
    expect(bodies(3)).toHaveLength(3)
    expect(source()).toBe('/api/stream/4/original')
  })

  test('a double tap asks once', async () => {
    const { player, playing, key, bodies, hold } = make()
    await playing(1, 2, 3)
    const answer = hold(3)
    player.playRow(key(2))
    player.playRow(key(2))
    await answer()
    expect(bodies(3).filter((body) => !body.next)).toHaveLength(1)
  })

  test('uses the tap for iOS before the server has answered', async () => {
    const { player, key, unlock, list } = make()
    await list(1)
    player.playRow(key(0))
    expect(unlock).toHaveBeenCalled()
  })

  test('a play the browser refuses leaves it paused, one tap from playing', async () => {
    const { player, playing, key, audio } = make()
    await playing(1, 2)
    audio.refusePlay = true
    player.playRow(key(1))
    await settled()
    expect(player.shown.value).toEqual({ trackId: 2, status: 'paused', message: null })
    expect(player.playing.value).toBe(false)
    audio.refusePlay = false
    player.play()
    // Within the tap.
    expect(audio.plays.at(-1)!.src).toBe('/api/stream/2/original')
    await audio.ready(200)
    expect(player.playing.value).toBe(true)
  })

  test('leaves the queue, and the order goes on from it', async () => {
    const { player, playing, key } = make()
    await playing(1, 2, 3, 4)
    player.dispatch({ type: 'toggleQueue', keys: [key(1), key(2)] })
    player.playRow(key(2))
    await settled()
    expect(player.working.value).toMatchObject({ queue: [key(1)], current: key(2), place: key(2) })
  })

  test('the current row starts again without asking the server', async () => {
    const { player, playing, key, bodies, audio, hear } = make()
    await playing(1, 2)
    await hear(10)
    player.playRow(key(0))
    expect(audio.currentTime).toBe(0)
    expect(bodies(1)).toHaveLength(1)
  })

  test('a 401 asks for a login, and the current song plays on', async () => {
    const { player, playing, prepares, key, source, current } = make()
    await playing(1, 2, 3)
    prepares.set(3, () => errors.login())
    player.playRow(key(2))
    await settled()
    expect(loginNeeded.value).toBe(true)
    expect(source()).toBe('/api/stream/1/original')
    expect(current()).toBe(1)
    expect(player.shown.value).toEqual({ trackId: 1, status: 'playing', message: null })
    expect(player.playing.value).toBe(true)
  })

  test('a 401 with nothing playing keeps the row, with Retry', async () => {
    const { player, prepares, key, source, list } = make()
    await list(1, 2)
    prepares.set(2, () => errors.login())
    player.playRow(key(1))
    await settled()
    expect(player.shown.value).toMatchObject({ trackId: 2, status: 'failed' })
    prepares.delete(2)
    player.play()
    await settled()
    expect(source()).toBe('/api/stream/2/original')
  })

  test('without a network it tries for 10 minutes, then offers Retry and skips nothing', async () => {
    const { player, prepares, key, bodies, current, list } = make()
    await list(1, 2)
    prepares.set(1, errors.network())
    player.playRow(key(0))
    await vi.advanceTimersByTimeAsync(1000)
    expect(player.shown.value).toEqual({
      trackId: 1, status: 'loading', message: 'The server cannot be reached',
    })
    await vi.advanceTimersByTimeAsync(580_000)
    expect(player.shown.value).toMatchObject({ trackId: 1, status: 'loading' })
    await vi.advanceTimersByTimeAsync(40_000)
    expect(player.shown.value).toEqual({
      trackId: 1, status: 'failed', message: 'The server cannot be reached.',
    })
    expect(bodies(2)).toHaveLength(0)
    prepares.delete(1)
    player.play()
    await settled()
    expect(current()).toBe(1)
  })

  test('while another song is heard it tries for 30 seconds only', async () => {
    const { player, playing, prepares, key, bodies, hear } = make()
    await playing(1, 2, 3)
    prepares.set(3, errors.network())
    player.playRow(key(2))
    await hear(40)
    expect(bodies(3)).toHaveLength(6)
    expect(player.shown.value).toMatchObject({ trackId: 1, status: 'playing' })
  })

  test('a dead spot between two songs ends without a tap', async () => {
    const { player, playing, prepares, audio, source } = make()
    prepares.set(2, errors.network())
    await playing(1, 2)
    audio.finish()
    await vi.advanceTimersByTimeAsync(180_000)
    expect(player.playing.value).toBe(true)
    prepares.delete(2)
    await vi.advanceTimersByTimeAsync(15_000)
    expect(source()).toBe('/api/stream/2/original')
    expect(audio.paused).toBe(false)
  })

  test('a page that slept for an hour between two songs stays silent', async () => {
    const { player, playing, prepares, audio } = make()
    prepares.set(2, errors.network())
    await playing(1, 2)
    audio.finish()
    await vi.advanceTimersByTimeAsync(3000)
    prepares.delete(2)
    vi.setSystemTime(Date.now() + 3_600_000)
    await vi.advanceTimersByTimeAsync(15_000)
    expect(player.playing.value).toBe(false)
    expect(player.shown.value).toMatchObject({ trackId: 2, status: 'failed' })
  })

  test('a request without an answer is made again after 15 seconds', async () => {
    const { player, prepares, key, bodies, source, list } = make()
    await list(1)
    prepares.set(1, new Promise(() => {}))
    player.playRow(key(0))
    await vi.advanceTimersByTimeAsync(14_999)
    expect(bodies(1)).toHaveLength(1)
    prepares.delete(1)
    await vi.advanceTimersByTimeAsync(1001)
    expect(source()).toBe('/api/stream/1/original')
  })

  test('opening fig again does not wait for the next try', async () => {
    const { player, prepares, key, source, page, list } = make()
    await list(1)
    prepares.set(1, errors.network())
    player.playRow(key(0))
    await vi.advanceTimersByTimeAsync(8000)
    prepares.delete(1)
    page.setVisibility('hidden')
    await settled()
    expect(source()).toBe('')
    page.setVisibility('visible')
    await settled()
    expect(source()).toBe('/api/stream/1/original')
  })

  test('opening fig again goes on at once with a song that broke off', async () => {
    const { playing, audio, page } = make()
    await playing(1)
    for (const delay of [1, 2, 4]) {
      audio.fail(MEDIA_ERROR.network)
      await vi.advanceTimersByTimeAsync(delay * 1000)
    }
    audio.fail(MEDIA_ERROR.network)
    const loads = audio.loads.length
    page.setVisibility('visible')
    expect(audio.loads).toHaveLength(loads + 1)
  })

  test('a network that comes back is used at once', async () => {
    const { player, prepares, key, source, page, list } = make()
    await list(1)
    prepares.set(1, errors.network())
    player.playRow(key(0))
    await vi.advanceTimersByTimeAsync(8000)
    prepares.delete(1)
    page.window.dispatchEvent(new Event('online'))
    await settled()
    expect(source()).toBe('/api/stream/1/original')
  })

  test('pausing while it is prepared loads it paused', async () => {
    const { player, playing, key, hold, audio } = make()
    await playing(1, 2)
    const answer = hold(2)
    player.playRow(key(1))
    player.pause()
    await answer()
    expect(audio.src).toBe('/api/stream/2/original')
    expect(audio.plays.map((play) => play.src)).not.toContain('/api/stream/2/original')
    expect(player.playing.value).toBe(false)
  })
})

describe('the next row', () => {
  test('is prepared after every change that makes it another one', async () => {
    const { player, playing, key, prepared } = make()
    await playing(1, 2, 3, 4, 5)
    expect(prepared(true)).toEqual([2])
    player.dispatch({ type: 'toggleQueue', keys: [key(3)] })
    await settled()
    expect(prepared(true)).toEqual([2, 4])
    player.dispatch({ type: 'toggleQueue', keys: [key(3)] })
    await settled()
    player.dispatch({ type: 'remove', keys: [key(1)] })
    await settled()
    expect(prepared(true)).toEqual([2, 4, 2, 3])
    player.dispatch({ type: 'setRepeat', repeat: 'track' })
    await settled()
    expect(prepared(true)).toEqual([2, 4, 2, 3, 1])
    // Nothing about the next row has changed.
    player.dispatch({ type: 'append', trackIds: [6] })
    await settled()
    expect(prepared(true)).toHaveLength(5)
  })

  test('starts in the event that ends the current one, and becomes current', async () => {
    const { playing, audio, current, prepared, player } = make()
    await playing(1, 2, 3)
    audio.finish()
    expect(audio.plays.at(-1)).toEqual({ src: '/api/stream/2/original', during: 'ended' })
    expect(current()).toBe(2)
    await settled()
    expect(prepared(true)).toEqual([2, 3])
    expect(player.shown.value).toMatchObject({ trackId: 2 })
  })

  test('only the latest answer is used', async () => {
    const { player, playing, key, hold, audio } = make()
    const [two, four] = [hold(2), hold(4)]
    await playing(1, 2, 3, 4)
    player.dispatch({ type: 'toggleQueue', keys: [key(3)] })
    await four()
    await two()
    audio.finish()
    expect(audio.src).toBe('/api/stream/4/original')
  })

  test('the old one does not play when the current song ends before the new one is ready', async () => {
    const { player, playing, key, hold, audio, current } = make()
    await playing(1, 2, 3, 4)
    const four = hold(4)
    player.dispatch({ type: 'toggleQueue', keys: [key(3)] })
    audio.finish()
    expect(audio.src).toBe('/api/stream/1/original')
    expect(player.shown.value).toMatchObject({ trackId: 4, status: 'loading' })
    await four()
    expect(audio.src).toBe('/api/stream/4/original')
    expect(current()).toBe(4)
    expect(player.working.value.queue).toEqual([])
  })

  test('an answer for the old next row after the song has moved on changes nothing', async () => {
    const { player, playing, key, hold, audio, current } = make()
    const two = hold(2)
    await playing(1, 2, 3)
    player.playRow(key(2))
    await settled()
    await audio.ready(200)
    await two()
    audio.finish()
    await settled()
    // 3 was the last row.
    expect(audio.src).toBe('/api/stream/3/original')
    expect(current()).toBeNull()
  })

  test('removing it while it is prepared goes to the one after', async () => {
    const { player, playing, key, hold, audio } = make()
    const two = hold(2)
    await playing(1, 2, 3)
    player.dispatch({ type: 'remove', keys: [key(1)] })
    await two()
    await settled()
    audio.finish()
    expect(audio.src).toBe('/api/stream/3/original')
  })

  test('removing it between two songs goes to the one after', async () => {
    const { player, playing, key, hold, audio, current } = make()
    hold(2)
    await playing(1, 2, 3)
    audio.finish()
    expect(player.shown.value).toMatchObject({ trackId: 2, status: 'loading' })
    player.dispatch({ type: 'remove', keys: [key(1)] })
    await settled()
    expect(audio.src).toBe('/api/stream/3/original')
    expect(current()).toBe(3)
  })

  test('removing the current row plays it to its end, then goes on in its place', async () => {
    const { player, playing, key, audio, current } = make()
    await playing(1, 2, 3)
    player.dispatch({ type: 'remove', keys: [key(0)] })
    await settled()
    expect(player.shown.value).toMatchObject({ trackId: 1, status: 'playing' })
    expect(nowPlaying.value?.trackId).toBe(1)
    audio.finish()
    await settled()
    expect(current()).toBe(2)
  })

  test('the same song in two rows is followed by row', async () => {
    const { player, playing, key, audio, prepared } = make()
    await playing(1, 2, 1, 3)
    player.dispatch({ type: 'toggleQueue', keys: [key(2)] })
    await settled()
    audio.finish()
    expect(player.working.value.current).toBe(key(2))
    await settled()
    expect(prepared(true)).toEqual([2, 1, 2])
  })

  test('is prepared again after a song is loaded by hand, even when it is the same', async () => {
    const { player, playing, key, audio, prepared } = make()
    await playing(1, 2, 3)
    player.dispatch({ type: 'toggleQueue', keys: [key(2)] })
    await settled()
    player.playRow(key(1))
    await settled()
    await audio.ready(200)
    expect(prepared(true)).toEqual([2, 3, 3])
    audio.finish()
    expect(audio.src).toBe('/api/stream/3/original')
  })

  test('is prepared again when the quality changes', async () => {
    const { playing, bodies } = make()
    await playing(1, 2)
    deviceSettings.value = { ...deviceSettings.value, quality: 'smaller' }
    await settled()
    expect(bodies(2).map((body) => body.quality)).toEqual(['auto', 'smaller'])
  })

  test('is not looked for while the system holds the music, and is when it goes on', async () => {
    const { player, playing, key, audio, prepared } = make()
    await playing(1, 2, 3)
    audio.interrupt()
    player.dispatch({ type: 'toggleQueue', keys: [key(2)] })
    await settled()
    expect(player.playing.value).toBe(false)
    expect(prepared(true)).toEqual([2])
    void audio.play()
    await settled()
    expect(player.playing.value).toBe(true)
    expect(prepared(true)).toEqual([2, 3])
  })

  test('without a login it waits for one', async () => {
    const { playing, prepares, prepared, audio } = make()
    prepares.set(2, () => errors.login())
    await playing(1, 2)
    expect(prepared(true)).toEqual([2])
    expect(audio.src).toBe('/api/stream/1/original')
    prepares.delete(2)
    loginNeeded.value = false
    await settled()
    expect(prepared(true)).toEqual([2, 2])
    audio.finish()
    expect(audio.src).toBe('/api/stream/2/original')
  })
})

describe('stopping, and starting again', () => {
  test('stop-after ends there, clears itself, and Play goes on with the next', async () => {
    const { player, playing, key, audio, current } = make()
    await playing(1, 2)
    player.dispatch({ type: 'setStopAfter', key: key(0) })
    audio.finish()
    await settled()
    expect(player.working.value.stopAfter).toBeNull()
    expect(player.playing.value).toBe(false)
    expect(nowPlaying.value).toBeNull()
    player.play()
    await settled()
    expect(current()).toBe(2)
  })

  test('after the last song Play starts from the top', async () => {
    const { player, playing, audio, current } = make()
    await playing(1)
    audio.finish()
    await settled()
    expect(current()).toBeNull()
    player.play()
    await settled()
    expect(current()).toBe(1)
  })

  test('repeat song counts as a new listen each time', async () => {
    const { player, playing, audio, hear, events } = make()
    await playing(1, 2)
    player.dispatch({ type: 'setRepeat', repeat: 'track' })
    await settled()
    await hear(120)
    audio.finish()
    await audio.ready(200)
    await hear(120)
    expect(audio.src).toBe('/api/stream/1/original')
    expect(events.map(({ event }) => [event.trackId, event.kind])).toEqual([[1, 'play'], [1, 'play']])
  })

  test('a song that failed is asked for again by Retry, where it stopped', async () => {
    const { player, playing, audio, bodies, hear } = make()
    await playing(1, 2)
    await hear(20)
    audio.fail(MEDIA_ERROR.network)
    for (let seconds = 0; seconds < 620; seconds++) {
      await vi.advanceTimersByTimeAsync(1000)
      if (!audio.error) audio.fail(MEDIA_ERROR.network)
    }
    expect(player.shown.value).toMatchObject({ trackId: 1, status: 'failed' })
    expect(player.shown.value?.message).toBeTruthy()
    player.play()
    await settled()
    expect(bodies(1)).toHaveLength(2)
    await audio.ready(200)
    expect(audio.currentTime).toBe(20)
  })
})

describe('Next and Previous', () => {
  test('Next pressed twice quickly goes two rows on', async () => {
    const { player, playing, hold, audio, current } = make()
    await playing(1, 2, 3, 4)
    const two = hold(2)
    player.next()
    player.next()
    await settled()
    await two()
    expect(audio.src).toBe('/api/stream/3/original')
    expect(current()).toBe(3)
    // 2 was never heard, so it is not what Previous goes back to.
    player.previous()
    await settled()
    expect(current()).toBe(1)
  })

  test('Previous takes a Next back that has not happened yet', async () => {
    const { player, playing, hold, audio } = make()
    await playing(1, 2, 3)
    const two = hold(2)
    player.next()
    player.previous()
    await two()
    expect(audio.src).toBe('/api/stream/1/original')
    expect(player.shown.value).toEqual({ trackId: 1, status: 'playing', message: null })
  })

  test('Previous starts the song again after 5 seconds, and goes back before that', async () => {
    const { player, playing, audio, hear, current } = make()
    await playing(1, 2)
    player.next()
    await settled()
    await audio.ready(200)
    await hear(8)
    player.previous()
    expect(audio.currentTime).toBe(0)
    expect(current()).toBe(2)
    player.previous()
    await settled()
    expect(current()).toBe(1)
    expect(player.working.value.history).toEqual([])
  })

  test('Previous passes a missing song on the way back', async () => {
    const { player, playing, audio, prepares, current } = make()
    await playing(1, 2, 3)
    for (let i = 0; i < 2; i++) {
      player.next()
      await settled()
      await audio.ready(200)
    }
    prepares.set(2, errors.missing())
    player.previous()
    await settled()
    expect(current()).toBe(1)
  })
})

describe('songs that cannot be played', () => {
  test('a missing one is skipped with a message', async () => {
    const { player, playing, prepares, key, current } = make()
    await playing(1, 2, 3, 4)
    prepares.set(3, errors.missing())
    player.playRow(key(2))
    await settled()
    expect(said()).toEqual(['“Song 3” is missing from the library, so it was skipped.'])
    expect(current()).toBe(4)
    expect(player.tracks.get(3)?.missing).toBe(true)
    expect(player.working.value.rows).toHaveLength(4)
  })

  test('one known to be missing, or unknown to the server, is passed over with a message', async () => {
    const { library, playing, audio, current, player } = make()
    library.set(2, track(2, { missing: true }))
    library.delete(3)
    await playing(1, 2, 4, 3, 5)
    expect(player.tracks.get(3)).toMatchObject({ missing: true, title: '' })
    audio.finish()
    await settled()
    expect(current()).toBe(4)
    expect(said()).toEqual(['“Song 2” is missing from the library, so it was skipped.'])
    await audio.ready(200)
    audio.finish()
    expect(current()).toBe(5)
    expect(said()[1]).toBe('A song is missing from the library, so it was skipped.')
  })

  test('a missing one that is back plays when it is chosen', async () => {
    const { library, playing, player, key, current } = make()
    library.set(2, track(2, { missing: true }))
    await playing(1, 2)
    library.set(2, track(2))
    player.playRow(key(1))
    await settled()
    expect(current()).toBe(2)
    expect(player.tracks.get(2)?.missing).toBe(false)
  })

  test('ten failures in a row stop playback', async () => {
    const { player, prepares, prepared, key, list } = make()
    const ids = Array.from({ length: 15 }, (_, i) => i + 1)
    await list(...ids)
    for (const id of ids) prepares.set(id, id % 2 ? errors.missing() : { status: 'failed', message: 'No' })
    player.playRow(key(0))
    await settled()
    await settled()
    expect(prepared(false)).toEqual(ids.slice(0, 10))
    expect(player.playing.value).toBe(false)
    expect(said().at(-1)).toMatch(/^Playback stopped/)
  })

  test('failures push old rows out of an endless list, but not the song that is heard', async () => {
    const { player, prepares, playing, current, key } = make()
    await playing(1)
    const trackIds = Array.from({ length: 16 }, (_, i) => i + 2)
    player.dispatch({ type: 'startDynamic', playlistId: 3, name: 'Any', trackIds })
    for (let index = 0; index < 6; index++) {
      player.playRow(key(index))
      await settled()
    }
    expect(current()).toBe(7)
    for (let id = 8; id <= 15; id++) prepares.set(id, errors.missing())
    player.playRow(key(6))
    await settled()
    await settled()
    expect(current()).toBe(16)
    // Damaged state would be thrown away after a reload.
    const saved = { working: player.working.value, positionMs: 0 }
    expect(parseSaved(saved)).toEqual(saved)
    player.previous()
    await settled()
    expect(current()).toBe(7)
  })

  test('similar songs, once or without an end, are one step to undo, and what plays goes on', async () => {
    const { player, playing, current } = make()
    await playing(1, 2, 3)
    const before = player.working.value
    const picks = [{ trackId: 4, why: [{ kind: 'years' as const }] }, { trackId: 5 }]
    const rows = () => player.working.value.rows.map((row) => row.trackId)
    for (const action of [{ type: 'addSimilar', picks }, { type: 'startSimilar', name: 'Any', picks }] as const) {
      player.dispatch(action)
      await settled()
      expect([rows(), current(), player.playing.value]).toEqual([[1, 2, 3, 4, 5], 1, true])
      player.undo()
      expect(player.working.value).toEqual(before)
    }
    expect(said()).toEqual([])
  })

  test('nine failures and a good one play on, and start the count again', async () => {
    const { player, prepares, key, current, audio, list } = make()
    await list(...Array.from({ length: 21 }, (_, i) => i + 1))
    for (let id = 1; id <= 19; id++) if (id !== 10) prepares.set(id, errors.missing())
    player.playRow(key(0))
    await settled()
    await settled()
    expect(current()).toBe(10)
    await audio.ready(200)
    player.next()
    await settled()
    await settled()
    expect(current()).toBe(20)
  })

  test('a song that plays starts the count again, also when nobody touches anything', async () => {
    const { prepares, playing, key, player, current, audio } = make()
    await playing(...Array.from({ length: 20 }, (_, i) => i + 1))
    // Looking ahead never gets an answer, so the end of a song has to try each one.
    const answer = (body: { next: boolean }) => (body.next ? { status: 'pending' } : errors.missing())
    for (let id = 2; id <= 18; id++) if (id !== 10) prepares.set(id, answer)
    player.playRow(key(1))
    await settled()
    await settled()
    expect(current()).toBe(10)
    await audio.ready(200)
    await settled()
    audio.finish()
    await settled()
    await settled()
    expect(current()).toBe(19)
    expect(said().filter((message) => message.startsWith('Playback stopped'))).toEqual([])
  })

  test('ten failures ahead of the current song stop looking, and playback stops at its end', async () => {
    const { prepares, playing, prepared, audio, player } = make()
    const ids = Array.from({ length: 15 }, (_, i) => i + 2)
    for (const id of ids) prepares.set(id, errors.missing())
    await playing(1, ...ids)
    await settled()
    expect(prepared(true)).toEqual(ids.slice(0, 10))
    audio.finish()
    await settled()
    expect(prepared(false)).toEqual([1])
    expect(player.playing.value).toBe(false)
    expect(said().at(-1)).toMatch(/^Playback stopped/)
  })

  test('a file that cannot be decoded is asked for once more without its codec', async () => {
    const { library, prepares, playing, bodies, audio, player, prepared } = make()
    library.set(1, track(1, { codec: 'flac' }))
    prepares.set(1, (body: { playable: string[] }) =>
      ready(1, body.playable.includes('flac') ? 'original' : 'aac-160'))
    await playing(1, 2)
    audio.fail(MEDIA_ERROR.decode)
    await settled()
    expect(bodies(1).map((body) => body.playable)).toEqual([['mp3', 'flac'], ['mp3']])
    expect(audio.src).toBe('/api/stream/1/aac-160')
    expect(player.shown.value).toMatchObject({ trackId: 1, status: 'loading' })
    // The next row was kept.
    expect(prepared(true)).toEqual([2])

    audio.fail(MEDIA_ERROR.decode)
    await settled()
    expect(bodies(1)).toHaveLength(2)
    expect(audio.src).toBe('/api/stream/2/original')
    expect(said()).toEqual(['“Song 1” could not be played, so it was skipped.'])
  })
})

describe('the commands', () => {
  test('append, queue, and play now', async () => {
    const { playing, player, current } = make()
    await playing(1, 2)
    commands.current.append([3])
    commands.current.queue([4, 5])
    const ids = () => player.working.value.rows.map((row) => row.trackId)
    expect(ids()).toEqual([1, 2, 3, 4, 5])
    expect(player.working.value.queue).toHaveLength(2)
    commands.current.playNow([6, 7])
    await settled()
    expect(ids()).toEqual([1, 6, 7, 2, 3, 4, 5])
    expect(current()).toBe(6)
    commands.current.undo!()
    commands.current.undo!()
    expect(ids()).toEqual([1, 2, 3])
  })

  test('play next goes before the queue while shuffled, once, and is one undo step', async () => {
    const { playing, player, audio, current } = make()
    await playing(1, 2, 3)
    player.dispatch({ type: 'setShuffle', shuffle: 'tracks' })
    commands.current.queue([4])
    const ids = () => player.working.value.rows.map((row) => row.trackId)
    commands.current.playNext([5, 6])
    expect(ids()).toEqual([1, 5, 6, 2, 3, 4])
    expect(current()).toBe(1)
    commands.current.undo!()
    expect(ids()).toEqual([1, 2, 3, 4])
    expect(player.working.value.queue).toHaveLength(1)
    commands.current.playNext([5, 6])
    const heard: (number | null | undefined)[] = []
    for (let i = 0; i < 4; i++) {
      audio.finish()
      await settled()
      heard.push(current())
      await audio.ready(200)
    }
    expect(heard.slice(0, 3)).toEqual([5, 6, 4])
    expect([2, 3, 4]).toContain(heard[3])
  })

  test('replace while music plays: the song plays on, then the new list; undo brings the old one back', async () => {
    const { playing, player, audio, current } = make()
    await playing(1, 2)
    commands.current.replace([8, 9], { playlistId: 5, name: 'Morning', revision: 2 })
    await settled()
    expect(player.working.value.loadedFrom?.name).toBe('Morning')
    expect(player.shown.value).toMatchObject({ trackId: 1, status: 'playing' })
    commands.current.undo!()
    expect(current()).toBe(1)
    commands.current.replace([8, 9])
    await settled()
    audio.finish()
    await settled()
    expect(current()).toBe(8)
  })

  test('replace while paused: Play starts the new list', async () => {
    const { playing, player, current } = make()
    await playing(1, 2)
    commands.current.togglePlay()
    commands.current.replace([8, 9])
    expect(player.shown.value).toBeNull()
    commands.current.togglePlay()
    await settled()
    expect(current()).toBe(8)
  })

  test('seek and toggle', async () => {
    const { playing, audio, player } = make()
    await playing(1)
    commands.current.seek(50_000)
    expect(audio.currentTime).toBe(50)
    commands.current.togglePlay()
    expect(audio.paused).toBe(true)
    expect(player.playing.value).toBe(false)
    commands.current.togglePlay()
    expect(audio.paused).toBe(false)
  })
})

describe('listening', () => {
  test('a play is sent, and the numbers on the screen are fetched again', async () => {
    const { playing, hear, events, player, library } = make()
    const before = statsChanged.value
    await playing(1, 2)
    library.set(1, track(1, { stats: { ...track(1).stats, playCount: 7 } }))
    await hear(101)
    expect(events).toMatchObject([{ profileId: 1, event: { trackId: 1, kind: 'play' } }])
    expect(statsChanged.value).toBe(before + 1)
    expect(player.tracks.get(1)?.stats.playCount).toBe(7)
  })

  test('moving on early is a skip', async () => {
    const { playing, hear, events, player } = make()
    await playing(1, 2)
    await hear(20)
    player.next()
    await settled()
    await vi.advanceTimersByTimeAsync(0)
    expect(events).toMatchObject([{ event: { trackId: 1, kind: 'skip', fraction: 0.1 } }])
  })

  test('lastPlayedAt follows while it plays', async () => {
    const { playing, hear, player } = make()
    await playing(1)
    expect(deviceSettings.value.lastPlayedAt).toBe(START / 1000)
    await hear(65)
    expect(deviceSettings.value.lastPlayedAt).toBeGreaterThanOrEqual(START / 1000 + 60)
    player.pause()
    const { lastPlayedAt } = deviceSettings.value
    await vi.advanceTimersByTimeAsync(120_000)
    expect(deviceSettings.value.lastPlayedAt).toBe(lastPlayedAt)
  })
})

const noState = ({ path, method }: { path: string; method: string }) =>
  path === '/api/device/state' && method === 'GET' ? errors.network() : undefined

describe('coming back', () => {
  test('after a reload the playlist and the position are there, paused, and one tap plays', async () => {
    const { storage } = await leave([1, 2, 3], 42_000)
    const { player, audio, current, prepared } = make({ storage })
    await settled()
    expect(player.working.value.rows).toHaveLength(3)
    expect(current()).toBe(1)
    expect(player.playing.value).toBe(false)
    expect(player.position.value.positionMs).toBe(42_000)
    expect(nowPlaying.value).toEqual({ trackId: 1, positionMs: 42_000, playing: false })
    expect(audio.plays).toEqual([])
    // Nothing more is converted before someone listens.
    expect(prepared(true)).toEqual([])
    player.play()
    expect(audio.plays).toHaveLength(1)
    await audio.ready(200)
    expect(audio.currentTime).toBe(42)
    await settled()
    expect(prepared(true)).toEqual([2])
  })

  test('a song that is gone says nothing until someone presses Play', async () => {
    const { storage } = await leave([1, 2], 42_000)
    const { player, prepares, current } = make({ storage })
    prepares.set(1, errors.missing())
    await settled()
    expect(said()).toEqual([])
    expect(current()).toBe(1)
    player.play()
    await settled()
    expect(said()).toHaveLength(1)
    expect(current()).toBe(2)
  })

  test('the position is saved while playing, when hidden, and when the page closes', async () => {
    const { playing, hear, page, states, storage } = make()
    await playing(1, 2)
    await hear(12)
    const stored = () =>
      (JSON.parse(storage.getItem('fig.state.1')!) as { data: { positionMs: number } }).data.positionMs
    expect(stored()).toBeGreaterThanOrEqual(10_000)
    await hear(3)
    page.setVisibility('hidden')
    await settled()
    expect(stored()).toBe(15_000)
    expect(states.get(1)).toMatchObject({ state: { data: { positionMs: 15_000 } } })
    await hear(2)
    page.window.dispatchEvent(new Event('pagehide'))
    expect(stored()).toBe(17_000)
  })

  test('an empty playlist is not saved until something is in it', async () => {
    const { calls, page, player } = make()
    await settled()
    page.setVisibility('hidden')
    page.window.dispatchEvent(new Event('pagehide'))
    await vi.advanceTimersByTimeAsync(60_000)
    const puts = () => calls.filter((call) => call.method === 'PUT')
    expect(puts()).toEqual([])
    page.window.dispatchEvent(new Event('pageshow'))
    player.dispatch({ type: 'append', trackIds: [1] })
    await settled()
    expect(puts()).toHaveLength(1)
  })

  test('damaged state gives an empty playlist', async () => {
    const { storage } = await leave([1], 0)
    storage.setItem('fig.state.1', '{"data":{"working":{"rows":[{"key":"a","trackId":1}],"order":[]}}}')
    const { player } = make({ storage })
    await settled()
    expect(player.working.value.rows).toEqual([])
  })

  test('a state that could not be loaded is not overwritten, and comes when it can', async () => {
    const { states } = await leave([1, 2], 9000)
    const { player, net, calls, page } = make({ states, handle: noState })
    await settled()
    page.setVisibility('hidden')
    await vi.advanceTimersByTimeAsync(20_000)
    expect(calls.filter((call) => call.method === 'PUT')).toEqual([])
    net.handle = () => undefined
    page.window.dispatchEvent(new Event('online'))
    await settled()
    expect(player.working.value.rows).toHaveLength(2)
    expect(player.position.value.positionMs).toBe(9000)
  })

  test('changes made before that stay, and the old playlist is offered', async () => {
    const { states } = await leave([1, 2], 9000)
    const { player, net, calls, page } = make({ states, handle: noState })
    await settled()
    player.dispatch({ type: 'append', trackIds: [7] })
    await vi.advanceTimersByTimeAsync(20_000)
    expect(calls.filter((call) => call.method === 'PUT')).toEqual([])
    net.handle = () => undefined
    page.window.dispatchEvent(new Event('online'))
    await settled()
    const ids = () => player.working.value.rows.map((row) => row.trackId)
    expect(ids()).toEqual([7])
    expect(calls.filter((call) => call.method === 'PUT')).toHaveLength(1)
    messages.mock.calls.at(-1)![1]!.run()
    expect(ids()).toEqual([1, 2])
    player.undo()
    expect(ids()).toEqual([7])
  })

  test('what is done before the state is there is done after', async () => {
    const { states } = await leave([1, 2], 0)
    let answer: (value: unknown) => void = () => {}
    const { player } = make({
      states,
      handle: ({ path }) =>
        path === '/api/device/state' ? new Promise((resolve) => (answer = resolve)) : undefined,
    })
    commands.current.append([9])
    expect(player.working.value.rows).toEqual([])
    answer(states.get(1))
    await settled()
    expect(player.working.value.rows.map((row) => row.trackId)).toEqual([1, 2, 9])
  })
})

describe('another profile', () => {
  test('stops, credits the listen and saves the state for the old one, then brings the new one back paused', async () => {
    const { storage } = await leave([5, 6], 30_000, 2)
    const { player, playing, hear, events, audio, current } = make({ storage })
    await playing(1, 2, 3)
    await hear(20)
    profileId.value = 2
    expect(audio.paused).toBe(true)
    await settled()
    await vi.advanceTimersByTimeAsync(0)
    expect(events).toMatchObject([{ profileId: 1, event: { trackId: 1, kind: 'skip' } }])
    expect(JSON.parse(storage.getItem('fig.state.1')!)).toMatchObject({
      data: { positionMs: 20_000, working: { rows: [{ trackId: 1 }, { trackId: 2 }, { trackId: 3 }] } },
    })
    expect(current()).toBe(5)
    expect(player.playing.value).toBe(false)
    expect(player.position.value.positionMs).toBe(30_000)
    player.undo()
    expect(current()).toBe(5)

    profileId.value = 1
    await settled()
    expect(current()).toBe(1)
    expect(player.position.value.positionMs).toBe(20_000)
  })

  test('a second change while the first is loading ends with the last one', async () => {
    const { player, net, playing, states, calls } = make()
    await playing(1)
    const state = (id: number) => {
      const key = `row${id}`
      const working = {
        ...player.working.value, rows: [{ key, trackId: id }], order: [key], current: null,
        place: null, history: [], queue: [],
      }
      return { state: { savedAt: 1, data: { working, positionMs: 0 } } }
    }
    const answers = new Map<number, (value: unknown) => void>()
    net.handle = (call) =>
      call.path === '/api/device/state' && call.method === 'GET'
        ? new Promise((resolve) => answers.set(call.profileId, resolve))
        : undefined
    profileId.value = 2
    await settled()
    profileId.value = 3
    await settled()
    answers.get(3)!(state(33))
    await settled()
    answers.get(2)!(state(22))
    await settled()
    expect(player.working.value.rows.map((row) => row.trackId)).toEqual([33])
    // Nothing was saved for the one that never arrived.
    expect(states.has(2)).toBe(false)
    expect(calls.filter((call) => call.method === 'PUT').map((call) => call.profileId)).not.toContain(2)
  })

  test('a row on its way for the old profile never plays', async () => {
    const { player, playing, hold, key, audio } = make()
    await playing(1, 2)
    const two = hold(2)
    player.playRow(key(1))
    profileId.value = 2
    await two()
    expect(audio.src).toBe('/api/stream/1/original')
    expect(player.shown.value).toBeNull()
  })

  test('no profile at all: it stops, and nothing can be added', async () => {
    const { player, playing, audio } = make()
    await playing(1)
    profileId.value = null
    await settled()
    expect(audio.paused).toBe(true)
    commands.current.append([1])
    expect(player.working.value.rows).toEqual([])
    // The system may resume the element by itself.
    void audio.play()
    await settled()
    expect(audio.paused).toBe(true)
  })
})
