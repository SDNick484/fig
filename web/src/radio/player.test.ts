import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { ApiError } from '../api/client'
import type { RadioNow } from '../api/types'
import { MEDIA_ERROR, settled } from '../player/fakeAudio'
import type { RadioOptions } from './player'
import { CLASSICAL, JAZZ, setupRadio, TEST_FM, type SetupRadio } from './testRadio'

const START = new Date('2026-03-01T20:00:00Z').getTime()
const MINUTE = 60_000
const HOUR = 60 * MINUTE

let one: SetupRadio
const make = (overrides?: Partial<RadioOptions>) => (one = setupRadio(overrides))
/** Example Jazz is heard for this long. */
async function playing(seconds = 20, overrides?: Partial<RadioOptions>) {
  make(overrides)
  one.radio.play(JAZZ)
  await one.begin()
  await one.hear(seconds)
  return one
}
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms)
const shown = () => one.radio.shown.value
const status = () => shown()?.status
const problem = (what: RadioNow['problem']) => () => ({ title: null, problem: what })

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(START)
})
afterEach(() => {
  one.radio.dispose()
  vi.useRealTimers()
})

describe('playing', () => {
  test('a tap joins the station at once, and nothing is shown before', async () => {
    make()
    expect(shown()).toBeNull()
    one.radio.play(JAZZ)
    expect(one.audio.plays).toHaveLength(1)
    expect(one.joins()).toEqual([{ station: 1, n: expect.any(Number) as number, from: null, at: null }])
    expect(shown()).toEqual({ station: JAZZ, status: 'joining', title: null, message: null })
    expect(one.radio.playing.value).toBe(true)
    await one.begin()
    expect(status()).toBe('playing')
  })

  test('n is a whole number below 2^48', () => {
    make()
    const random = vi.spyOn(crypto, 'getRandomValues')
    random.mockImplementation((array) => {
      ;(array as unknown as Uint16Array).fill(0xffff)
      return array
    })
    one.radio.play(JAZZ)
    random.mockRestore()
    expect(one.joins()[0]!.n).toBe(2 ** 48 - 1)
  })

  test('pause keeps the stream in the element, and resume joins the live program', async () => {
    await playing()
    one.radio.pause()
    // Taken away, a locked phone may take the buttons off its screen.
    expect(one.audio.src).not.toBe('')
    expect(one.audio.paused).toBe(true)
    await settled()
    expect(status()).toBe('paused')
    expect(one.radio.playing.value).toBe(false)
    await wait(MINUTE)
    // The server lets go of a listener that falls behind.
    one.audio.emit('error')
    one.audio.emit('ended')
    await wait(HOUR)
    expect(one.joins()).toHaveLength(1)
    expect(status()).toBe('paused')
    one.radio.resume()
    const [first, second] = one.joins()
    expect(second).toMatchObject({ station: 1, from: null, at: null })
    expect(second!.n).not.toBe(first!.n)
    expect(status()).toBe('joining')
  })

  test('pause and resume in one breath: the pause that arrives late changes nothing', async () => {
    await playing()
    one.radio.pause()
    one.radio.resume()
    one.audio.emit('pause')
    one.audio.emit('emptied')
    one.audio.emit('abort')
    one.audio.emit('error')
    one.audio.emit('ended')
    await settled()
    expect(status()).toBe('joining')
    expect(one.joins()).toHaveLength(2)
    await one.begin()
    expect(status()).toBe('playing')
  })

  test('two stations one right after the other: only the second one counts', async () => {
    make()
    one.radio.play(JAZZ)
    one.radio.play(CLASSICAL)
    // The play() of the first one is refused now, and what is left of its events comes in.
    one.audio.emit('playing')
    await settled()
    expect(shown()).toMatchObject({ station: CLASSICAL, status: 'joining' })
    await one.begin()
    expect(status()).toBe('playing')
    expect(one.joins().map(({ station }) => station)).toEqual([1, 2])
  })

  test('a second tap on the station that plays does not break it off', async () => {
    await playing()
    one.radio.play(JAZZ)
    one.radio.resume()
    expect(one.joins()).toHaveLength(1)
  })

  test.each(['playing', 'paused'])('stop ends everything, also the connection: %s', async (before) => {
    await playing()
    if (before === 'paused') one.radio.pause()
    // Without it, a browser goes on loading.
    const load = vi.spyOn(one.audio, 'load')
    one.radio.stop()
    expect(load).toHaveBeenCalledOnce()
    expect(shown()).toBeNull()
    expect(one.radio.playing.value).toBe(false)
    expect(one.audio.src).toBe('')
    const questions = one.asked.length
    await wait(HOUR)
    one.page.window.dispatchEvent(new Event('online'))
    one.radio.resume()
    expect(one.joins()).toHaveLength(1)
    expect(one.asked).toHaveLength(questions)
  })

  test('next and previous go through the stations and around the end', () => {
    make()
    one.radio.play(TEST_FM)
    one.radio.next()
    expect(shown()!.station).toEqual(JAZZ)
    one.radio.previous()
    expect(shown()!.station).toEqual(TEST_FM)
    one.radio.previous()
    expect(shown()!.station).toEqual(CLASSICAL)
  })

  test('next and previous after the station was removed, with one station, and with none', () => {
    make()
    one.radio.play(CLASSICAL)
    one.stations.value = [JAZZ, TEST_FM]
    one.radio.previous()
    expect(shown()!.station).toEqual(TEST_FM)
    one.stations.value = [JAZZ]
    one.radio.next()
    expect(shown()!.station).toEqual(JAZZ)
    one.radio.next()
    expect(one.joins()).toHaveLength(3)
    one.stations.value = null
    one.radio.next()
    expect(shown()!.station).toEqual(JAZZ)
  })

  test('a new name of the station is shown', () => {
    make()
    one.radio.play(JAZZ)
    one.stations.value = [{ ...JAZZ, name: 'Evening jazz' }]
    expect(shown()!.station.name).toBe('Evening jazz')
  })

  test('the volume follows the slider, and the silence keeps its own', () => {
    make()
    one.volume.value = 0.3
    one.radio.play(JAZZ)
    one.volume.value = 0.2
    expect(one.audio.volume).toBe(0.2)
    expect(one.quiet.volume).toBe(1)
  })

  test('a browser that wants a tap gets one', async () => {
    make()
    one.audio.refusePlay = true
    one.radio.play(JAZZ)
    await settled()
    expect(shown()).toMatchObject({ status: 'paused', message: expect.stringContaining('browser') as string })
    expect(one.radio.playing.value).toBe(false)
  })
})

describe('a break', () => {
  test.each([
    ['an error', () => one.audio.fail(MEDIA_ERROR.network)],
    ['an end', () => void one.cut()],
  ])('%s: the first new try is made inside the event, and goes on where the sound was', async (_, breakOff) => {
    await playing(20)
    breakOff()
    expect(one.audio.plays).toHaveLength(2)
    expect(one.audio.plays[1]!.during).not.toBeNull()
    expect(status()).toBe('stalled')
    const [first, second] = one.joins()
    expect(second).toMatchObject({ station: 1, from: first!.n, at: 20_000 })
    expect(second!.n).not.toBe(first!.n)
    await settled()
    await one.begin()
    expect(status()).toBe('playing')
  })

  test('10 seconds in which the position stands still, and not 9', async () => {
    await playing(20)
    await wait(9000)
    expect(one.joins()).toHaveLength(1)
    await wait(1000)
    expect(one.joins()).toHaveLength(2)
  })

  test('the page has no timers, and the events of the players are enough', async () => {
    await playing(20, { timers: { set: () => 0, clear: () => {} } })
    one.audio.starve()
    vi.setSystemTime(Date.now() + 10_000)
    one.quiet.emit('timeupdate')
    expect(one.joins()).toHaveLength(2)
    await one.refuse()
    vi.setSystemTime(Date.now() + 1000)
    one.quiet.emit('timeupdate')
    expect(one.joins()).toHaveLength(3)
  })

  test('the next tries come after 1, 2, 4, 8, and then every 15 seconds', async () => {
    await playing(20)
    one.audio.fail(MEDIA_ERROR.network)
    let made = one.joins().length
    for (const seconds of [1, 2, 4, 8, 15, 15, 15]) {
      await one.refuse()
      await wait(seconds * 1000 - 1)
      expect(one.joins()).toHaveLength(made)
      await wait(1)
      expect(one.joins()).toHaveLength(++made)
    }
    const joins = one.joins()
    expect(new Set(joins.map(({ n }) => n)).size).toBe(joins.length)
    // None of the later ones had sound, so all of them go on from the first.
    expect(joins.slice(1).every(({ from, at }) => from === joins[0]!.n && at === 20_000)).toBe(true)
  })

  test('it goes on from the last stream that was heard, by its own time', async () => {
    await playing(20)
    one.audio.fail(MEDIA_ERROR.network)
    await one.begin()
    await one.hear(7)
    one.audio.fail(MEDIA_ERROR.network)
    const [, second, third] = one.joins()
    expect(third).toMatchObject({ from: second!.n, at: 7000 })
  })

  test.each([
    ['the network is back', () => void one.page.window.dispatchEvent(new Event('online'))],
    ['the page is shown', () => one.page.setVisibility('visible')],
  ])('no waiting when %s, and one try is enough', async (_, sign) => {
    await playing(20)
    one.audio.fail(MEDIA_ERROR.network)
    await one.refuse()
    one.page.setVisibility('hidden')
    expect(one.joins()).toHaveLength(2)
    sign()
    expect(one.joins()).toHaveLength(3)
    sign()
    expect(one.joins()).toHaveLength(3)
  })

  test('neither of them touches a station that plays', async () => {
    await playing(20)
    one.page.window.dispatchEvent(new Event('online'))
    one.page.setVisibility('visible')
    expect(one.joins()).toHaveLength(1)
  })

  test('the sound is back while a try waits for its turn: nothing joins again', async () => {
    await playing(20)
    one.audio.starve()
    await wait(10_000) // The first new try, which hangs.
    await wait(10_000) // Given up. The next one waits for a second.
    expect(one.joins()).toHaveLength(2)
    await one.begin()
    expect(status()).toBe('playing')
    await one.hear(30)
    one.page.window.dispatchEvent(new Event('online'))
    expect(one.joins()).toHaveLength(2)
  })

  test('sound that comes back without a word from the browser counts too', async () => {
    await playing(20)
    one.audio.starve()
    expect(status()).toBe('stalled')
    one.audio.readyState = 4
    one.audio.advance(1)
    expect(status()).toBe('playing')
    expect(one.quiet.paused).toBe(true)
  })

  test('a station that sends a second at a time is not asked without a pause', async () => {
    await playing(20)
    for (let i = 0; i < 3; i++) {
      await one.cut()
      await wait(4000)
      await one.begin()
      await one.hear(1)
    }
    const before = one.joins().length
    await one.cut()
    expect(one.joins()).toHaveLength(before)
    await wait(8000)
    await one.begin()
    await one.hear(6)
    const later = one.joins().length
    await one.cut()
    expect(one.joins()).toHaveLength(later + 1)
  })

  test('after 10 minutes by the clock it has failed, and Play joins the live program', async () => {
    await playing(20)
    one.audio.fail(MEDIA_ERROR.network)
    await wait(9 * MINUTE)
    expect(status()).toBe('stalled')
    await wait(MINUTE + 1000)
    expect(shown()).toMatchObject({ status: 'failed', message: expect.stringContaining('10 minutes') as string })
    expect(one.radio.playing.value).toBe(false)
    expect(one.audio.src).toBe('')
    expect(one.quiet.paused).toBe(true)
    const tries = one.joins().length
    await wait(HOUR)
    one.page.window.dispatchEvent(new Event('online'))
    expect(one.joins()).toHaveLength(tries)
    one.radio.resume()
    expect(one.joins().at(-1)).toMatchObject({ from: null })
    await one.begin()
    expect(shown()).toMatchObject({ status: 'playing', message: null })
  })

  test('a device that slept through the 10 minutes does not begin to play when it wakes', async () => {
    let steady = 0
    await playing(20, { steady: () => steady })
    one.audio.fail(MEDIA_ERROR.network)
    await one.refuse()
    const tries = one.joins().length
    // The steady clock stood still, and so did the timers.
    vi.setSystemTime(Date.now() + HOUR)
    steady += 1
    one.page.setVisibility('visible')
    expect(status()).toBe('failed')
    expect(one.joins()).toHaveLength(tries)
  })

  test('a clock that is set back does not hide a break', async () => {
    await playing(20)
    vi.setSystemTime(Date.now() - 5 * HOUR)
    await wait(10_000)
    expect(one.joins()).toHaveLength(2)
  })

  test('a pause that nobody here asked for is a pause', async () => {
    await playing(20)
    one.audio.interrupt()
    expect(status()).toBe('paused')
    await wait(HOUR)
    expect(one.joins()).toHaveLength(1)
    expect(one.quiet.paused).toBe(true)
  })

  test('so is one that stops the silence during a break', async () => {
    await playing(20)
    one.audio.starve()
    one.quiet.interrupt()
    expect(status()).toBe('paused')
    await wait(HOUR)
    expect(one.joins()).toHaveLength(1)
  })

  test.each(['pause', 'stop'] as const)('%s while a try waits: it never comes', async (what) => {
    await playing(20)
    one.audio.fail(MEDIA_ERROR.network)
    await one.refuse()
    one.radio[what]()
    await wait(HOUR)
    expect(one.joins()).toHaveLength(2)
    expect(one.quiet.paused).toBe(true)
  })
})

describe('silence', () => {
  test('it is allowed inside the tap, and ends with the first sound', async () => {
    make()
    one.radio.play(JAZZ)
    expect(one.quiet.plays).toHaveLength(1)
    expect(one.quiet.paused).toBe(false)
    await one.begin()
    expect(one.quiet.paused).toBe(true)
  })

  test('it begins when the player waits, and has no gap until the sound is back', async () => {
    await playing(20)
    const before = one.quiet.plays.length
    const paused = vi.spyOn(one.quiet, 'pause')
    one.audio.starve()
    expect(one.quiet.paused).toBe(false)
    await wait(10_000)
    await one.refuse()
    await wait(1000)
    await one.refuse()
    await wait(2000)
    expect(one.joins().length).toBeGreaterThan(3)
    expect(one.quiet.plays).toHaveLength(before + 1)
    expect(paused).not.toHaveBeenCalled()
    await one.begin()
    expect(one.quiet.paused).toBe(true)
  })

  test.each([
    ['an error', () => one.audio.fail(MEDIA_ERROR.network)],
    ['an end', () => void one.cut()],
  ])('it begins with %s', async (_, breakOff) => {
    await playing(20)
    breakOff()
    expect(one.quiet.paused).toBe(false)
  })

  test('without it, or when it is refused, the rest is the same', async () => {
    await playing(20, { createSilence: null })
    one.audio.fail(MEDIA_ERROR.network)
    expect(one.joins()).toHaveLength(2)
    one.radio.dispose()
    make()
    one.quiet.refusePlay = true
    one.radio.play(JAZZ)
    await one.begin()
    expect(status()).toBe('playing')
  })
})

describe('names and problems', () => {
  test('the name is asked for when the sound begins, and every 10 seconds, with the position', async () => {
    make()
    one.server.now = () => ({ title: 'First song', problem: null })
    one.radio.play(JAZZ)
    expect(one.asked).toHaveLength(0)
    await one.begin()
    const { n } = one.joins()[0]!
    expect(one.asked.map(({ path }) => path)).toEqual([`/api/radio/stations/1/now?n=${n}&at=0`])
    expect(shown()!.title).toBe('First song')
    await one.hear(9)
    expect(one.asked).toHaveLength(1)
    await one.hear(2)
    expect(one.asked).toHaveLength(2)
    expect(one.asked[1]!.path).toMatch(/&at=(9|10)000$/)
    one.radio.pause()
    await wait(MINUTE)
    expect(one.asked).toHaveLength(2)
  })

  test('names are kept once in a row, 20 at most, until another station plays', async () => {
    let song = 0
    make()
    one.server.now = () => ({ title: `Song ${Math.floor(song++ / 2)}`, problem: null })
    one.radio.play(JAZZ)
    await one.begin()
    await one.hear(45)
    expect(one.radio.names.value.map(({ title }) => title)).toEqual(['Song 2', 'Song 1', 'Song 0'])
    expect(one.radio.names.value[2]!.at).toBe(START)
    await one.hear(500)
    expect(one.radio.names.value).toHaveLength(20)
    one.radio.pause()
    one.radio.resume()
    one.radio.stop()
    one.radio.play(JAZZ)
    expect(one.radio.names.value).toHaveLength(20)
    one.radio.play(CLASSICAL)
    expect(one.radio.names.value).toEqual([])
  })

  test('a station without names shows none', async () => {
    await playing()
    expect(shown()!.title).toBeNull()
    expect(one.radio.names.value).toEqual([])
  })

  test('an answer for an earlier station changes nothing', async () => {
    make()
    let answer: (now: RadioNow) => void = () => {}
    one.server.now = () => new Promise((resolve) => (answer = resolve))
    one.radio.play(JAZZ)
    await one.begin()
    const old = answer
    one.radio.play(CLASSICAL)
    expect(one.asked[0]!.signal.aborted).toBe(true)
    await one.begin()
    old({ title: 'Late song', problem: null })
    await settled()
    expect(shown()!.title).toBeNull()
    answer({ title: 'New song', problem: null })
    await settled()
    expect(shown()!.title).toBe('New song')
    expect(one.radio.names.value).toHaveLength(1)
  })

  test('no answer: it says so, asks about the stream that failed, and goes on trying', async () => {
    make()
    one.server.now = problem('no_answer')
    one.radio.play(JAZZ)
    const { n } = one.joins()[0]!
    await one.refuse()
    expect(one.asked[0]!.path).toBe(`/api/radio/stations/1/now?n=${n}&at=0`)
    expect(shown()).toMatchObject({ status: 'joining', message: 'The station does not answer.' })
    await one.refuse()
    await wait(1000)
    expect(one.joins()).toHaveLength(3)
    await one.begin()
    expect(shown()!.message).toBeNull()
  })

  test.each([
    ['too_many', 'Four other stations'],
    ['not_a_stream', 'nothing that fig can play'],
  ] as const)('%s is said, and not tried again', async (what, words) => {
    make()
    one.server.now = problem(what)
    one.radio.play(JAZZ)
    await one.refuse()
    expect(shown()).toMatchObject({ status: 'failed', message: expect.stringContaining(words) as string })
    const tries = one.joins().length
    await wait(HOUR)
    one.page.window.dispatchEvent(new Event('online'))
    expect(one.joins()).toHaveLength(tries)
    expect(one.quiet.paused).toBe(true)
  })

  test('a problem that is told after the sound came back is over', async () => {
    await playing(20)
    let answer: (now: RadioNow) => void = () => {}
    one.server.now = () => new Promise((resolve) => (answer = resolve))
    one.audio.fail(MEDIA_ERROR.network)
    await one.begin()
    answer({ title: null, problem: 'too_many' })
    await settled()
    expect(shown()).toMatchObject({ status: 'playing', message: null })
  })

  test('no network says so and is tried again, and radio that is off is not', async () => {
    make()
    one.server.now = () => new ApiError('network', 0, 'The server cannot be reached')
    one.radio.play(JAZZ)
    await one.refuse()
    expect(shown()).toMatchObject({ status: 'joining', message: 'The server cannot be reached.' })
    one.server.now = () => new ApiError('radio_off', 403, 'Radio is off')
    await one.refuse()
    expect(shown()).toMatchObject({ status: 'failed', message: 'Radio is off.' })
  })

  test('there is one question at a time', async () => {
    await playing(20)
    one.server.now = () => new Promise(() => {})
    one.audio.fail(MEDIA_ERROR.network)
    for (let i = 0; i < 5; i++) {
      await one.refuse()
      await wait(15_000)
    }
    expect(one.asked.filter(({ signal }) => !signal.aborted).length).toBeLessThanOrEqual(
      one.asked.length - 5,
    )
    expect(one.asked.at(-1)!.signal.aborted).toBe(false)
  })
})

describe('12 hours', () => {
  /** Sound for this long, in steps of 9 seconds, so that the position never stands still for long. */
  async function hours(count: number) {
    for (let left = count * HOUR; left > 0; left -= 9000) {
      vi.setSystemTime(Date.now() + 9000)
      one.audio.advance(9)
    }
    await settled()
  }

  test('without a touch it pauses and says so, and Play goes on', async () => {
    await playing(1)
    await hours(11.9)
    expect(status()).toBe('playing')
    await hours(0.2)
    expect(shown()).toMatchObject({ status: 'paused', message: expect.stringContaining('12 hours') as string })
    expect(one.audio.paused).toBe(true)
    one.radio.resume()
    await one.begin()
    expect(shown()).toMatchObject({ status: 'playing', message: null })
  })

  test.each([
    ['a touch', () => void one.page.window.dispatchEvent(new Event('pointerdown'))],
    ['a key', () => void one.page.window.dispatchEvent(new Event('keydown'))],
    ['a lock screen button', () => one.radio.resume()],
  ])('%s begins them again', async (_, touch) => {
    await playing(1)
    await hours(11)
    touch()
    await hours(11)
    expect(status()).toBe('playing')
    await hours(1.1)
    expect(status()).toBe('paused')
  })
})
