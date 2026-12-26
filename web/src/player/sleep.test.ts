import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import type { Timers } from '../listening/outbox'
import { timers } from '../listening/testing'
import { FakeAudio, MEDIA_ERROR, settled } from './fakeAudio'
import { createSleep } from './sleep'
import { errors, ready, resetPlayer, setup, type Setup } from './testPlayer'

const START = new Date('2026-03-01T22:00:00Z').getTime()
const MINUTE = 60_000

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(START)
})
afterEach(() => vi.useRealTimers())

describe('the clock', () => {
  /** Both clocks are moved by hand, and the browser's timer fires only when the test says so. */
  function clocks() {
    const at = { wall: START, steady: 5000 }
    const set = vi.fn<Timers['set']>(() => 1)
    const sleep = createSleep({
      now: () => at.wall,
      steady: () => at.steady,
      timers: { set, clear: () => {} },
      onTimer: () => {},
    })
    return { at, set, sleep }
  }

  test('counts whole minutes down, the one that has begun included', () => {
    const { at, sleep } = clocks()
    sleep.set(15)
    expect(sleep.state.value).toBe(15)
    const seen = [1, 59_999, 60_000, 60_001, 14 * MINUTE, 15 * MINUTE - 1].map((ms) => {
      at.wall = START + ms
      at.steady = 5000 + ms
      expect(sleep.check(true)).toBe(false)
      return sleep.state.value
    })
    expect(seen).toEqual([15, 15, 14, 14, 1, 1])
    at.wall = START + 15 * MINUTE
    expect(sleep.check(true)).toBe(true)
    expect(sleep.state.value).toBe('song')
    // It is said once.
    expect(sleep.check(true)).toBe(false)
  })

  test('asks to be woken when the number changes', () => {
    const { at, set, sleep } = clocks()
    sleep.set(15)
    expect(set.mock.lastCall![1]).toBe(MINUTE)
    at.wall += 90_000
    sleep.check(true)
    expect(set.mock.lastCall![1]).toBe(30_000)
  })

  test('a clock that is set back does not make it last longer', () => {
    const { at, sleep } = clocks()
    sleep.set(30)
    at.wall -= 5 * 60 * MINUTE
    at.steady += 30 * MINUTE
    expect(sleep.check(true)).toBe(true)
  })

  test('neither does a device that slept, whose steady clock stood still', () => {
    const { at, sleep } = clocks()
    sleep.set(30)
    at.wall += 30 * MINUTE
    // Nothing plays, so it is simply over.
    expect(sleep.check(false)).toBe(false)
    expect(sleep.state.value).toBeNull()
  })

  test('turned off, it is never due', () => {
    const { at, sleep } = clocks()
    sleep.set(15)
    sleep.set(null)
    at.wall += 60 * MINUTE
    expect(sleep.check(true)).toBe(false)
    expect(sleep.state.value).toBeNull()
  })
})

describe('in the player', () => {
  let one: Setup
  const make = (options?: Parameters<typeof setup>[0]) => (one = setup(options))
  /** The timers of a locked tablet: they never fire. */
  const frozen = { set: () => 0, clear: () => {} }
  afterEach(() => {
    one.player.dispose()
    resetPlayer()
  })

  const minutes = (n: number) => vi.advanceTimersByTimeAsync(n * MINUTE)
  const stopped = () => {
    expect(one.player.playing.value).toBe(false)
    expect(one.player.sleep.value).toBeNull()
    expect(one.engine.state.value.status).toBe('idle')
    expect(one.player.working.value.current).toBeNull()
  }
  /** Which songs the element was given, by id. */
  const given = () => one.audio.loads.map((url) => Number(url.split('/')[3]))

  test('the song plays to its end, nothing follows, and Play goes on with the next one', async () => {
    const { player, playing, audio, current } = make()
    await playing(1, 2, 3)
    const { rows, order } = player.working.value
    player.setSleep(15)
    expect(player.sleep.value).toBe(15)
    await minutes(14)
    expect(player.sleep.value).toBe(1)
    await minutes(1)
    expect(player.sleep.value).toBe('song')
    expect(player.playing.value).toBe(true)
    audio.advance(150)
    audio.finish()
    await settled()
    stopped()
    expect(given()).toEqual([1])
    expect(player.working.value).toMatchObject({ rows, order, place: order[0], stopAfter: null })

    player.play()
    await settled()
    await audio.ready(200)
    expect(current()).toBe(2)
    audio.finish()
    await settled()
    expect(current()).toBe(3)
  })

  test('before its time, songs follow each other as ever', async () => {
    const { player, playing, audio, current } = make()
    await playing(1, 2, 3)
    player.setSleep(15)
    await minutes(14)
    audio.finish()
    await settled()
    await audio.ready(200)
    expect(current()).toBe(2)
    await minutes(2)
    audio.finish()
    await settled()
    stopped()
    expect(given()).toEqual([1, 2])
  })

  test('a timer of the browser that never fires: the end of the song sees the time', async () => {
    const { player, playing, audio, prepared } = make({ timers: frozen })
    await playing(1, 2, 3)
    expect(prepared(true)).toEqual([2])
    player.setSleep(15)
    await minutes(20)
    // Nothing has noticed yet.
    expect(player.sleep.value).toBe(15)
    audio.finish()
    await settled()
    stopped()
    expect(given()).toEqual([1])
  })

  test('the page comes into view again, and the number is right', async () => {
    const { player, playing, page } = make({ timers: frozen })
    await playing(1, 2)
    player.setSleep(30)
    await minutes(12)
    page.setVisibility('hidden')
    page.setVisibility('visible')
    expect(player.sleep.value).toBe(18)
  })

  test('the clock of the device is set back by hours', async () => {
    const { player, playing, audio } = make({ timers: frozen })
    await playing(1, 2)
    player.setSleep(15)
    vi.setSystemTime(START - 5 * 60 * MINUTE)
    await minutes(15)
    audio.finish()
    await settled()
    stopped()
  })

  describe('repeat', () => {
    test('of one song: it stops, and Play plays the same song again', async () => {
      const { player, playing, audio, current, list } = make()
      await playing(1, 2)
      await list(3)
      player.dispatch({ type: 'setRepeat', repeat: 'track' })
      await settled()
      player.setSleep(15)
      await minutes(15)
      audio.finish()
      await settled()
      stopped()
      expect(given()).toEqual([1])
      player.play()
      await settled()
      expect(current()).toBe(1)
      await audio.ready(200)
      audio.finish()
      await settled()
      expect(current()).toBe(1)
      expect(player.playing.value).toBe(true)
    })

    test('of an album: Play goes on with its first song', async () => {
      const { player, playing, audio, library, current, key } = make()
      for (const id of [1, 2]) library.set(id, { ...library.get(id)!, album: 'One', albumArtist: 'Alex' })
      await playing(1, 2, 3)
      player.dispatch({ type: 'setRepeat', repeat: 'album' })
      player.playRow(key(1))
      await settled()
      await audio.ready(200)
      player.setSleep('song')
      audio.finish()
      await settled()
      stopped()
      player.play()
      await settled()
      expect(current()).toBe(1)
    })

    test('of the playlist: it stops at its last song too', async () => {
      const { player, playing, audio, current } = make()
      await playing(1)
      player.dispatch({ type: 'setRepeat', repeat: 'playlist' })
      await settled()
      player.setSleep('song')
      audio.finish()
      await settled()
      stopped()
      player.play()
      await settled()
      expect(current()).toBe(1)
    })
  })

  test('an endless list stops as well, and keeps its rows', async () => {
    const { player, picks, audio } = make()
    picks.next = () => ({ trackIds: [21, 22, 23] })
    const ids = Array.from({ length: 16 }, (_, i) => i + 1)
    player.dispatch({ type: 'startDynamic', playlistId: 3, name: 'Any', trackIds: ids })
    player.play()
    await settled()
    await audio.ready(200)
    player.setSleep(15)
    await minutes(15)
    audio.finish()
    await settled()
    stopped()
    expect(given()).toEqual([1])
    expect(player.working.value.rows.length).toBeGreaterThanOrEqual(16)
  })

  describe('while nothing plays', () => {
    test('paused when the time is up: it is over, and stops nothing later', async () => {
      const { player, playing, audio, current } = make()
      await playing(1, 2, 3)
      player.setSleep(15)
      await minutes(5)
      player.pause()
      await minutes(9)
      // Pausing does not hold it.
      expect(player.sleep.value).toBe(1)
      await minutes(1)
      expect(player.sleep.value).toBeNull()
      player.play()
      audio.finish()
      await settled()
      expect(current()).toBe(2)
      expect(player.playing.value).toBe(true)
    })

    test.each([
      ['by Play', () => one.player.play()],
      ['by the system', () => void one.audio.play()],
    ])('the same when no timer fired, and it goes on %s', async (_, go) => {
      const { player, playing, audio, current } = make({ timers: frozen })
      await playing(1, 2, 3)
      player.setSleep(15)
      await minutes(5)
      player.pause()
      await settled()
      await minutes(15)
      go()
      await settled()
      expect(player.playing.value).toBe(true)
      expect(player.sleep.value).toBeNull()
      audio.finish()
      await settled()
      expect(current()).toBe(2)
    })

    test('paused only after the time was up: the song still is the last one', async () => {
      const { player, playing, audio } = make({ timers: frozen })
      await playing(1, 2)
      player.setSleep(15)
      await minutes(16)
      player.pause()
      expect(player.sleep.value).toBe('song')
      player.play()
      audio.finish()
      await settled()
      stopped()
    })

    test('a song that failed is not one that plays', async () => {
      const { player, playing, audio } = make()
      await playing(1, 2)
      player.setSleep(15)
      audio.fail(MEDIA_ERROR.network)
      for (let seconds = 0; seconds < 620; seconds++) {
        await vi.advanceTimersByTimeAsync(1000)
        if (!audio.error) audio.fail(MEDIA_ERROR.network)
      }
      expect(player.shown.value?.status).toBe('failed')
      await minutes(15)
      expect(player.sleep.value).toBeNull()
    })
  })

  describe('End of this song', () => {
    test('is the end of this one', async () => {
      const { player, playing, audio } = make()
      await playing(1, 2)
      player.setSleep('song')
      expect(player.sleep.value).toBe('song')
      await minutes(1)
      expect(audio.paused).toBe(false)
      audio.finish()
      await settled()
      stopped()
    })

    test.each([
      ['Next', () => one.player.next(), 2],
      ['a tap on a row', () => one.player.playRow(one.key(2)), 3],
    ])('after %s it is the end of that song', async (_, go, id) => {
      const { player, playing, audio } = make()
      await playing(1, 2, 3, 4)
      player.setSleep('song')
      go()
      await settled()
      await audio.ready(200)
      expect(player.sleep.value).toBe('song')
      audio.finish()
      await settled()
      stopped()
      expect(given()).toEqual([1, id])
    })

    test('a song chosen by hand is still on its way when this one ends', async () => {
      const { player, playing, audio, hold, key, current } = make()
      await playing(1, 2, 3, 4)
      player.setSleep('song')
      const answer = hold(3)
      player.playRow(key(2))
      audio.finish()
      await answer()
      await audio.ready(200)
      expect(current()).toBe(3)
      expect(player.sleep.value).toBe('song')
      audio.finish()
      await settled()
      stopped()
    })

    test('turned off again, the next song is prepared and follows', async () => {
      const { player, playing, audio, current, engine } = make()
      await playing(1, 2)
      const setNext = vi.spyOn(engine, 'setNext')
      player.setSleep('song')
      expect(setNext.mock.lastCall![0]).toBeNull()
      player.setSleep(null)
      await settled()
      expect(setNext.mock.lastCall![0]).toMatchObject({ trackId: 2 })
      audio.finish()
      await settled()
      expect(current()).toBe(2)
    })

    test('a song that breaks off for good is over too', async () => {
      const { player, playing, audio, prepares, current } = make()
      await playing(1, 2)
      player.setSleep('song')
      prepares.set(1, () => errors.missing())
      audio.fail(MEDIA_ERROR.decode)
      await settled()
      expect(player.playing.value).toBe(false)
      expect(player.sleep.value).toBeNull()
      expect(given()).toEqual([1])
      player.play()
      await settled()
      expect(current()).toBe(2)
    })
  })

  describe('between two songs', () => {
    test.each([
      ['with timers', timers],
      ['without', frozen],
    ])('the time is up while the next one is prepared, %s: it never starts', async (_, used) => {
      const { player, playing, audio, hold, current } = make({ timers: used })
      const answer = hold(2)
      await playing(1, 2, 3)
      player.setSleep(15)
      await minutes(14)
      audio.finish()
      await settled()
      expect(player.playing.value).toBe(true)
      await minutes(2)
      await answer()
      stopped()
      expect(given()).toEqual([1])
      player.play()
      await settled()
      expect(current()).toBe(2)
    })
  })

  describe('two audio elements, near the end', () => {
    /** Song 1 has `left` seconds to go, and song 2 is open in the second element. */
    async function nearTheEnd(left: number, used = timers) {
      const spare = new FakeAudio()
      const { player, playing, audio, prepares } = make({ spare, timers: used })
      for (const id of [1, 2, 3]) prepares.set(id, { ...ready(id), mime: 'audio/flac' })
      await playing(1, 2, 3)
      audio.buffer(200)
      audio.advance(1)
      await vi.advanceTimersByTimeAsync(500)
      await vi.waitFor(() => expect(spare.src).toBe('blob:1'))
      await spare.ready(100)
      audio.advance(199 - left)
      const pass = async (ms: number) => {
        for (let t = 0; t < ms; t += 10) {
          for (const element of [audio, spare]) {
            if (element.paused || !element.src) continue
            if (element.currentTime + 0.01 >= element.duration - 1e-6) element.finish()
            else element.advance(0.01)
          }
          await vi.advanceTimersByTimeAsync(10)
        }
      }
      return { player, audio, spare, pass }
    }

    test('without a timer, the next song starts by the clock', async () => {
      const { spare, pass } = await nearTheEnd(0.2)
      await pass(300)
      expect(spare.plays).toHaveLength(1)
    })

    test.each([
      ['before the change is timed', 5, 4000],
      ['after it is timed', 0.4, 100],
    ])('the time is up %s: the song ends, and the next is not heard', async (_, left, due) => {
      const { player, audio, spare, pass } = await nearTheEnd(left)
      player.setSleep(due / MINUTE)
      await pass(due + 20)
      expect(player.sleep.value).toBe('song')
      await pass(left * 1000 - due - 100)
      expect(audio.paused).toBe(false)
      await pass(1000)
      stopped()
      expect(audio.currentTime).toBeCloseTo(200)
      expect(spare.plays).toEqual([])
      expect(spare.src).toBe('')
    })

    test('the same without a timer that fires: the change itself sees the time', async () => {
      const { player, audio, spare, pass } = await nearTheEnd(0.4, frozen)
      player.setSleep(100 / MINUTE)
      await pass(300)
      expect(player.sleep.value).toBe(1)
      await pass(1000)
      stopped()
      expect(audio.currentTime).toBeCloseTo(200)
      expect(spare.plays).toEqual([])
    })

    test('End of this song is chosen in the last moment', async () => {
      const { player, spare, pass } = await nearTheEnd(0.3)
      await pass(200)
      player.setSleep('song')
      await pass(500)
      stopped()
      expect(spare.plays).toEqual([])
    })

    test('the time is up just after the change: the new song is the one that plays', async () => {
      const { player, spare, pass } = await nearTheEnd(0.2)
      player.setSleep(400 / MINUTE)
      await pass(600)
      expect(spare.plays).toHaveLength(1)
      expect(player.sleep.value).toBe('song')
      expect(player.playing.value).toBe(true)
      spare.finish()
      await settled()
      stopped()
    })
  })

  describe('the mark on a row', () => {
    test('on a later row stays when the timer stops the music', async () => {
      const { player, playing, audio, key } = make()
      await playing(1, 2, 3)
      player.dispatch({ type: 'setStopAfter', key: key(1) })
      player.setSleep('song')
      audio.finish()
      await settled()
      stopped()
      expect(player.working.value.stopAfter).toBe(key(1))
    })

    test('stops the music first, and the timer runs on', async () => {
      const { player, playing, audio, key, current } = make()
      await playing(1, 2, 3)
      player.dispatch({ type: 'setStopAfter', key: key(0) })
      player.setSleep(15)
      audio.finish()
      await settled()
      expect(player.playing.value).toBe(false)
      expect(player.working.value.stopAfter).toBeNull()
      expect(player.sleep.value).toBe(15)
      player.play()
      await settled()
      await audio.ready(200)
      expect(current()).toBe(2)
      await minutes(15)
      audio.finish()
      await settled()
      stopped()
    })

    test('on the same row: both are used up by one stop', async () => {
      const { player, playing, audio, key } = make()
      await playing(1, 2)
      player.dispatch({ type: 'setStopAfter', key: key(0) })
      player.setSleep('song')
      audio.finish()
      await settled()
      stopped()
      expect(player.working.value.stopAfter).toBeNull()
    })
  })

  test('it is not saved, not sent, and no step to undo', async () => {
    const { player, playing, storage, states, page, key } = make()
    await playing(1, 2)
    const before = player.working.value
    player.setSleep(45)
    player.setSleep('song')
    expect(player.working.value).toBe(before)
    page.setVisibility('hidden')
    await settled()
    expect(storage.getItem('fig.state.1')).not.toMatch(/sleep/i)
    expect(JSON.stringify([...states])).not.toMatch(/sleep/i)
    player.dispatch({ type: 'remove', keys: [key(1)] })
    player.undo()
    expect(player.working.value.rows).toHaveLength(2)
    expect(player.sleep.value).toBe('song')
  })

  test('another profile ends it', async () => {
    const { player, playing } = make()
    await playing(1, 2)
    player.setSleep(15)
    profileId.value = 2
    expect(player.sleep.value).toBeNull()
    await settled()
    await minutes(20)
    expect(player.sleep.value).toBeNull()
  })

  test('after it has stopped, what was done to the list since counts', async () => {
    const { player, playing, audio, key, current } = make()
    await playing(1, 2, 3)
    player.dispatch({ type: 'setRepeat', repeat: 'track' })
    player.setSleep('song')
    audio.finish()
    await settled()
    // The song that would have come again is gone.
    player.dispatch({ type: 'remove', keys: [key(0)] })
    player.play()
    await settled()
    expect(current()).toBe(2)
  })
})
