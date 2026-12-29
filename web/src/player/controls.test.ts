import { signal } from '@preact/signals'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { JAZZ, setupRadio, type SetupRadio } from '../radio/testRadio'
import { commands } from './commands'
import { createControls, type Controls } from './controls'
import { settled } from './fakeAudio'
import { connectMediaSession, connectTitle } from './mediaSession'
import { resetPlayer, setup, type Setup } from './testPlayer'

const START = new Date('2026-03-01T22:00:00Z').getTime()
const MINUTE = 60_000

let songs: Setup
let radio: SetupRadio
let controls: Controls & { dispose(): void }
const ends: (() => void)[] = []

function make(options?: Parameters<typeof setup>[0]) {
  songs = setup(options)
  radio = setupRadio({ onTick: songs.player.checkSleep })
  controls = createControls(songs.player, radio.radio)
}
async function radioPlays() {
  radio.radio.play(JAZZ)
  await radio.begin()
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(START)
})
afterEach(() => {
  for (const end of ends.splice(0)) end()
  controls.dispose()
  radio.radio.dispose()
  songs.player.dispose()
  resetPlayer()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('songs and radio', () => {
  test('radio pauses the song, within the tap and before it joins', async () => {
    make()
    await songs.playing(1, 2, 3)
    const joined = vi.spyOn(radio.audio, 'play').mockImplementation(() => {
      expect(songs.audio.paused).toBe(true)
      return Promise.resolve()
    })
    radio.radio.play(JAZZ)
    expect(joined).toHaveBeenCalledOnce()
    expect(songs.player.playing.value).toBe(false)
  })

  test('the playlist, its position, and its undo steps are the same after radio', async () => {
    make()
    await songs.playing(1, 2, 3)
    songs.player.dispatch({ type: 'remove', keys: [songs.key(2)] })
    await songs.hear(30)
    const working = songs.player.working.value
    const position = songs.player.position.value
    await radioPlays()
    await radio.hear(30)
    controls.next()
    controls.previous()
    controls.seek(5000)
    radio.radio.stop()
    expect(songs.player.working.value).toBe(working)
    expect(songs.player.position.value).toEqual(position)
    songs.player.undo()
    expect(songs.player.working.value.rows).toHaveLength(3)
  })

  test.each<[string, () => void]>([
    ['a row of the playlist', () => songs.player.playRow(songs.key(1))],
    ['Play now', () => commands.current.playNow([5])],
    ['the play button', () => songs.player.play()],
    ['Next', () => songs.player.next()],
    ['an endless playlist', () => commands.current.playEndlessly?.(3, 'Never played', [7, 8])],
    ['the system, which starts the element itself', () => {
      void songs.audio.play()
    }],
  ])('%s ends the radio', async (_, start) => {
    make()
    await songs.playing(1, 2, 3)
    await radioPlays()
    start()
    await settled()
    expect(radio.radio.shown.value).toBeNull()
    expect(radio.audio.src).toBe('')
    expect(songs.player.playing.value).toBe(true)
  })

  test('what changes the playlist without playing it leaves the radio on', async () => {
    make()
    await songs.playing(1, 2, 3)
    await radioPlays()
    commands.current.append([4])
    commands.current.queue([5])
    commands.current.replace([6, 7])
    await settled()
    expect(radio.radio.shown.value).toMatchObject({ status: 'playing' })
  })

  test('a song while the radio waits for a dead station: the radio does not come back', async () => {
    make()
    await songs.list(1, 2)
    await radioPlays()
    radio.audio.fail(2)
    await radio.refuse()
    songs.player.playRow(songs.key(0))
    await settled()
    const joins = radio.joins().length
    await vi.advanceTimersByTimeAsync(20 * MINUTE)
    radio.page.window.dispatchEvent(new Event('online'))
    expect(radio.joins()).toHaveLength(joins)
    expect(radio.radio.shown.value).toBeNull()
    expect(songs.source()).toContain('/api/stream/1/')
  })

  test('a song that was on its way does not start over the radio', async () => {
    make()
    await songs.list(1)
    const answer = songs.hold(1)
    songs.player.playRow(songs.key(0))
    await settled()
    await radioPlays()
    await answer()
    expect(songs.audio.paused).toBe(true)
    expect(radio.radio.shown.value).toMatchObject({ status: 'playing' })
  })

  test('nothing about radio is saved or sent', async () => {
    make()
    await songs.playing(1, 2)
    await songs.hear(5)
    await radioPlays()
    await settled()
    const calls = songs.calls.length
    const stored = { ...localStorage }
    const written = vi.spyOn(songs.storage, 'setItem')
    await radio.hear(120)
    radio.radio.next()
    radio.radio.stop()
    await vi.advanceTimersByTimeAsync(MINUTE)
    const sent = JSON.stringify([songs.calls.slice(calls), written.mock.calls, { ...localStorage }])
    expect(sent).not.toMatch(/radio|Jazz|Classical/i)
    expect(songs.calls.slice(calls).filter(({ path }) => path === '/api/events' || path.startsWith('/api/stats')))
      .toEqual([])
    expect({ ...localStorage }).toEqual(stored)
  })
})

describe('the sleep timer', () => {
  test('goes on from songs to radio and back, and stops the radio at once when the time is up', async () => {
    make()
    await songs.playing(1, 2)
    songs.player.setSleep(15)
    await songs.hear(60)
    await radioPlays()
    await radio.hear(5 * 60)
    songs.player.play()
    await settled()
    expect(songs.player.sleep.value).toBe(9)
    await radioPlays()
    await radio.hear(8 * 60 + 58)
    expect(radio.radio.shown.value!.status).toBe('playing')
    expect(songs.player.sleep.value).toBe(1)
    await radio.hear(3)
    expect(radio.radio.shown.value).toMatchObject({ station: JAZZ, status: 'paused' })
    expect(songs.player.sleep.value).toBeNull()
    expect(songs.player.playing.value).toBe(false)
  })

  test('turned off, it stops nothing', async () => {
    make()
    songs.player.setSleep(15)
    await radioPlays()
    songs.player.setSleep(null)
    await radio.hear(16 * 60)
    expect(radio.radio.shown.value!.status).toBe('playing')
  })

  test('the timers of the page stand still: the radio looks at the clock', async () => {
    make({ timers: { set: () => 0, clear: () => {} } })
    songs.player.setSleep(15)
    await radioPlays()
    await radio.hear(15 * 60 + 1)
    expect(radio.radio.shown.value!.status).toBe('paused')
  })

  test('the end of a song is nothing that radio could wait for', async () => {
    make()
    await songs.playing(1, 2)
    songs.player.setSleep('song')
    await radioPlays()
    expect(songs.player.sleep.value).toBeNull()
  })
})

describe('the lock screen and the buttons', () => {
  function lockScreen() {
    vi.stubGlobal('MediaMetadata', class { constructor(init: object) { Object.assign(this, init) } })
    const handlers = new Map<string, (details: object) => void>()
    const session = {
      metadata: null as object | null,
      playbackState: 'none',
      setPositionState: vi.fn(),
      setActionHandler: (action: string, handler: () => void) => void handlers.set(action, handler),
    }
    const inUse = { ...songs.player, ...controls }
    ends.push(connectMediaSession(inUse, session as unknown as MediaSession), connectTitle(inUse))
    return { session, press: (action: string) => handlers.get(action)!({ action, seekTime: 12 }) }
  }

  test('they act on the radio while it is shown, and on the songs again after that', async () => {
    make()
    await songs.playing(1, 2, 3)
    await songs.hear(30)
    const { session, press } = lockScreen()
    expect(session.metadata).toMatchObject({ title: 'Song 1' })
    radio.server.now = () => ({ title: 'A song on air', problem: null })
    radio.radio.play(JAZZ)
    expect(session.metadata).toEqual({ title: 'Example Jazz' })
    expect(session.playbackState).toBe('playing')
    expect(session.setPositionState).toHaveBeenLastCalledWith()
    await radio.begin()
    expect(session.metadata).toEqual({ title: 'A song on air', artist: 'Example Jazz' })
    expect(document.title).toBe('A song on air, Example Jazz')

    const position = songs.player.position.value
    press('seekto')
    expect(songs.player.position.value).toEqual(position)
    press('pause')
    expect(radio.radio.shown.value!.status).toBe('paused')
    expect(session.playbackState).toBe('paused')
    press('play')
    expect(radio.radio.shown.value!.status).toBe('joining')
    press('nexttrack')
    expect(radio.radio.shown.value!.station.name).toBe('Sample Classical')
    press('previoustrack')
    expect(radio.radio.shown.value!.station.name).toBe('Example Jazz')
    expect(songs.current()).toBe(1)

    radio.radio.stop()
    expect(session.metadata).toMatchObject({ title: 'Song 1' })
    expect(session.setPositionState).toHaveBeenLastCalledWith(expect.objectContaining({ position: 30 }))
    press('play')
    expect(songs.player.playing.value).toBe(true)
    press('nexttrack')
    await settled()
    expect(songs.current()).toBe(2)
    expect(radio.radio.shown.value).toBeNull()
  })

  test('the play key is Pause while someone wants sound', async () => {
    make()
    await songs.playing(1)
    expect(controls.playing.value).toBe(true)
    controls.togglePlay()
    expect(controls.playing.value).toBe(false)
    await radioPlays()
    expect(controls.playing.value).toBe(true)
    controls.togglePlay()
    expect(radio.radio.shown.value!.status).toBe('paused')
    controls.togglePlay()
    expect(controls.playing.value).toBe(true)
    expect(songs.player.playing.value).toBe(false)
  })

  test('a title of its own is not needed for a station', () => {
    const live = signal({ station: JAZZ, status: 'joining' as const, title: null, message: null })
    make()
    ends.push(connectTitle({ ...songs.player, radio: live }))
    expect(document.title).toBe('Example Jazz')
  })
})
