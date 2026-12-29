// The player for radio, beside the one for songs. A station has no end and no position to go to, so
// all it does is join the live program, notice when the sound is gone, and join again.
//
// What locked phones do decided most of it: see docs/radio-lab.md. The first new try is made inside
// the event that says that the sound broke off, and silence plays until there is sound again.
// Nothing here is saved, and nothing says to anyone what is listened to.
import { batch, computed, effect, signal, type ReadonlySignal } from '@preact/signals'
import { ApiError } from '../api/client'
import type { RadioNow, RadioProblem, Station } from '../api/types'
import type { Page, Timers } from '../listening/outbox'
import { createSilence } from './silence'

export interface RadioShown {
  station: Station
  /** `joining` until the first sound, and `stalled` when it was there and is gone. */
  status: 'joining' | 'playing' | 'stalled' | 'paused' | 'failed'
  /** The song's name, if the station sends it. */
  title: string | null
  message: string | null
}

export interface RadioPlayer {
  /** Null: the player bar belongs to songs. */
  readonly shown: ReadonlySignal<RadioShown | null>
  /** Someone wants sound, so the button is Pause. */
  readonly playing: ReadonlySignal<boolean>
  /** The last 20 names, the newest first. `at` is in milliseconds since 1970. */
  readonly names: ReadonlySignal<{ title: string; at: number }[]>
  play(station: Station): void
  resume(): void
  pause(): void
  next(): void
  previous(): void
  /** Ends radio, and shown is null. */
  stop(): void
}

export interface RadioOptions {
  audio: HTMLAudioElement
  /** See silence.ts. */
  createSilence: (() => HTMLAudioElement) | null
  stations: ReadonlySignal<Station[] | null>
  volume: ReadonlySignal<number>
  request: (path: string, signal: AbortSignal) => Promise<unknown>
  page: Page
  timers: Timers
  /** About once a second while someone wants sound, also where the timers of the page stand still. */
  onTick?: () => void
  /** The time in milliseconds since 1970. */
  now?: () => number
  /** Milliseconds that only go forward. They can stand still while the device sleeps. */
  steady?: () => number
}

const TICK_MS = 1000
const NAME_MS = 10_000
/** This long without movement is a break, whatever the browser says. */
const STILL_MS = 10_000
/** The waits that songs use. The first try after a break is at once. */
const RETRY_MS = [1000, 2000, 4000, 8000, 15_000]
/** After this much sound the waits start over. A station that sends a second at a time stays slow. */
const RECOVERED_MS = 5000
const KEEP_TRYING_MS = 10 * 60_000
const UNTOUCHED_MS = 12 * 60 * 60_000
const MOST_NAMES = 20
const HAVE_FUTURE_DATA = 3

const PROBLEMS: Record<RadioProblem, { message: string; final: boolean }> = {
  no_answer: { message: 'The station does not answer.', final: false },
  not_a_stream: { message: 'The station sends nothing that fig can play.', final: true },
  too_many: { message: 'Four other stations are playing, and fig plays no more at a time.', final: true },
}
const GAVE_UP = 'The sound did not come back within 10 minutes.'
const UNTOUCHED = 'Paused, because nobody has touched fig for 12 hours.'
const WANTS_TAP = 'The browser did not let the radio play by itself.'

/** Below 2^48. */
function randomNumber(): number {
  const [a, b, c] = crypto.getRandomValues(new Uint16Array(3)) as unknown as [number, number, number]
  return a * 2 ** 32 + b * 2 ** 16 + c
}

interface Mark {
  now: number
  steady: number
}

export function createRadioPlayer(options: RadioOptions): RadioPlayer & { dispose(): void } {
  const { audio, page, timers, stations } = options
  const now = options.now ?? (() => Date.now())
  const steady = options.steady ?? (() => performance.now())

  const station = signal<Station | null>(null)
  const status = signal<RadioShown['status']>('joining')
  const title = signal<string | null>(null)
  const message = signal<string | null>(null)
  const names = signal<{ title: string; at: number }[]>([])
  /** Someone wants sound. While this is false, nothing that happens to the element is a break. */
  const wanted = signal(false)
  /** The station that `names` belongs to. */
  let named: number | null = null

  const mark = (): Mark => ({ now: now(), steady: steady() })
  /** By the clock that moved further: one can be set back, and the other stops while a device sleeps. */
  const since = (start: Mark) => Math.max(now() - start.now, steady() - start.steady)

  /** The number of the stream that the element has. */
  let n = 0
  /** There is sound, as far as the browser says. */
  let sounding = false
  /** When that began. */
  let soundedFrom = mark()
  /** There was sound since someone asked for it. */
  let begun = false
  let position = 0
  /** When the position moved, or when the element got its stream. */
  let moved = mark()
  /** When there was sound for the last time, or when someone asked for it. */
  let lastSound = mark()
  /** The last stream that had sound, and how far, so that the next one goes on there. */
  let heard: { n: number; at: number } | null = null
  /** How often it was tried again since the sound was last there for a while. */
  let tries = 0
  /** A try that waits for its turn. */
  let retry: { from: Mark; ms: number } | null = null
  let asked: Mark | null = null
  let asking: AbortController | null = null
  let touched = mark()
  let ticked = mark()
  let timer: unknown = null

  const silence = createSilence({ create: options.createSilence, onPaused: () => halt(), onBeat: check })

  // Joining

  /** Everything up to play() happens at once, inside the tap or the event that asked for it. */
  function join(): void {
    retry = null
    sounding = false
    const mine = (n = randomNumber())
    const from = heard ? `&from=${heard.n}&at=${heard.at}` : ''
    audio.src = `/api/radio/stations/${station.peek()!.id}/stream?n=${mine}${from}`
    position = audio.currentTime
    moved = mark()
    ;(audio.play() as Promise<void> | undefined)?.catch((error: unknown) => {
      // Other refusals come with an error event, or belong to a stream that was replaced.
      const refused = (error as { name?: unknown } | null)?.name === 'NotAllowedError'
      if (refused && mine === n && wanted.peek()) halt(WANTS_TAP)
    })
  }

  /** Joins the live program because someone asked for it. */
  function begin(next: Station): void {
    forget()
    heard = null
    begun = false
    tries = 0
    lastSound = mark()
    batch(() => {
      if (named !== next.id) names.value = []
      named = next.id
      station.value = next
      status.value = 'joining'
      title.value = null
      message.value = null
      wanted.value = true
    })
    // The browser lets it play later, when nobody taps, because it plays now.
    silence.start()
    join()
    schedule()
  }

  /** Drops what is still on its way. */
  function forget(): void {
    retry = null
    asked = null
    asking?.abort()
    asking = null
    if (timer !== null) timers.clear(timer)
    timer = null
  }

  /** No sound from here on. The events that this fires find `wanted` false. */
  function quiet(): void {
    wanted.value = false
    sounding = false
    forget()
    silence.stop()
    audio.pause()
  }

  /** Ends the connection too. */
  function release(): void {
    audio.removeAttribute('src')
    // Without this the connection stays open.
    audio.load()
  }

  function halt(why: string | null = null, as: 'paused' | 'failed' = 'paused'): void {
    if (!wanted.peek()) return
    batch(() => {
      quiet()
      // Paused, the stream stays in the element: the trials that kept the buttons on a locked phone
      // did so (docs/radio-lab.md, case 3). The browser reads no more of it, and the server lets go
      // of a listener that falls behind.
      if (as === 'failed') release()
      status.value = as
      message.value = why
    })
  }

  // Breaks

  /** The sound is there. */
  function sound(): void {
    // A try that still waits for its turn would break off what has just come back.
    retry = null
    if (sounding) return
    sounding = true
    begun = true
    soundedFrom = lastSound = moved = mark()
    silence.stop()
    batch(() => {
      status.value = 'playing'
      message.value = null
    })
    askName()
  }

  function noteHeard(): void {
    if (sounding && audio.currentTime > 0) heard = { n, at: Math.round(audio.currentTime * 1000) }
  }

  /** The player has run dry, or worse. */
  function dry(): void {
    noteHeard()
    sounding = false
    silence.start()
    status.value = begun ? 'stalled' : 'joining'
  }

  function lost(): void {
    dry()
    if (since(lastSound) >= KEEP_TRYING_MS) return halt(GAVE_UP, 'failed')
    ask()
    const wait = tries === 0 ? 0 : RETRY_MS[Math.min(tries, RETRY_MS.length) - 1]!
    tries++
    // At once and inside the event: a locked device may never run a timer.
    if (wait === 0) return join()
    retry = { from: mark(), ms: wait }
    schedule()
  }

  /** A sign that things may work again: do not wait for the next try. */
  function hurry(): void {
    check()
    if (wanted.peek() && retry) join()
  }

  function schedule(): void {
    if (timer !== null) timers.clear(timer)
    const ms = retry ? Math.min(TICK_MS, Math.max(1, retry.ms - since(retry.from))) : TICK_MS
    timer = timers.set(() => {
      timer = null
      check()
      if (wanted.peek()) schedule()
    }, ms)
  }

  /** From the timer and from the events of both elements: a locked device may stop either. */
  function check(): void {
    if (!wanted.peek()) return
    if (since(ticked) >= TICK_MS) {
      ticked = mark()
      options.onTick?.()
      if (!wanted.peek()) return
    }
    if (audio.currentTime !== position) {
      position = audio.currentTime
      moved = mark()
      // Not every browser says `playing` again after it has waited.
      if (!sounding && !audio.paused && audio.readyState >= HAVE_FUTURE_DATA) sound()
      if (sounding) {
        lastSound = moved
        noteHeard()
        if (since(soundedFrom) >= RECOVERED_MS) tries = 0
      }
    }
    if (since(touched) >= UNTOUCHED_MS) halt(UNTOUCHED)
    else if (!sounding && since(lastSound) >= KEEP_TRYING_MS) halt(GAVE_UP, 'failed')
    else if (retry) {
      if (since(retry.from) >= retry.ms) join()
    } else if (since(moved) >= STILL_MS) lost()
    else if (sounding) askName()
  }

  // The element. An event may be left over from an earlier stream, or come from what this file did
  // itself, so each handler checks that the element is in the state that belongs to the event.

  const listening = new AbortController()
  const on = (target: EventTarget, type: string, run: () => void) =>
    target.addEventListener(type, run, { signal: listening.signal, capture: true })
  const onAudio = (type: string, run: () => void) =>
    on(audio, type, () => {
      if (wanted.peek()) run()
    })

  onAudio('playing', () => {
    if (!audio.paused && audio.readyState >= HAVE_FUTURE_DATA) sound()
  })
  onAudio('timeupdate', check)
  onAudio('waiting', () => {
    if (sounding && audio.readyState < HAVE_FUTURE_DATA) dry()
  })
  onAudio('error', () => {
    if (audio.error) lost()
  })
  onAudio('ended', () => {
    if (audio.ended) lost()
  })
  onAudio('pause', () => {
    // A phone call, or the system. A browser also says it just before `ended`.
    if (audio.paused && !audio.ended && !audio.error) halt()
  })

  const touch = () => {
    touched = mark()
  }
  on(page.window, 'pointerdown', touch)
  on(page.window, 'keydown', touch)
  on(page.window, 'online', hurry)
  on(page.document, 'visibilitychange', () => {
    if (page.document.visibilityState !== 'hidden') hurry()
  })

  // Names and problems

  function askName(): void {
    if (!asked || since(asked) >= NAME_MS) ask()
  }

  /** The song's name, or why there is no sound. There is one question at a time, the newest. */
  function ask(): void {
    asking?.abort()
    const mine = (asking = new AbortController())
    asked = mark()
    const at = Math.round(audio.currentTime * 1000)
    const path = `/api/radio/stations/${station.peek()!.id}/now?n=${n}&at=${at}`
    options.request(path, mine.signal).then(
      (answer) => {
        if (mine !== asking) return
        asking = null
        const { title: name, problem } = answer as RadioNow
        if (sounding) setTitle(name || null)
        else if (problem) explain(PROBLEMS[problem])
      },
      (error: unknown) => {
        if (mine !== asking) return
        asking = null
        if (sounding || !(error instanceof ApiError)) return
        explain({ message: error.message.replace(/\.?$/, '.'), final: error.code === 'radio_off' })
      },
    )
  }

  function explain(problem: { message: string; final: boolean } | undefined): void {
    if (!problem) return
    if (problem.final) halt(problem.message, 'failed')
    else message.value = problem.message
  }

  function setTitle(name: string | null): void {
    batch(() => {
      title.value = name
      if (name === null || names.peek()[0]?.title === name) return
      names.value = [{ title: name, at: now() }, ...names.peek()].slice(0, MOST_NAMES)
    })
  }

  // What people do

  function play(next: Station): void {
    touch()
    if (station.peek()?.id === next.id) hurry()
    if (!wanted.peek() || station.peek()?.id !== next.id) begin(next)
  }

  function step(by: 1 | -1): void {
    const list = stations.peek()
    const current = station.peek()
    touch()
    if (!current || !list?.length) return
    const at = list.findIndex(({ id }) => id === current.id)
    // A station that was removed meanwhile is before the first one, and after the last one.
    const to = at < 0 && by < 0 ? list.length - 1 : (at + by + list.length) % list.length
    play(list[to]!)
  }

  const stopVolume = effect(() => {
    audio.volume = options.volume.value
  })

  function stop(): void {
    if (!station.peek()) return
    batch(() => {
      quiet()
      release()
      station.value = null
    })
  }

  return {
    shown: computed(() => {
      const current = station.value
      if (!current) return null
      return {
        // It may have another name by now.
        station: stations.value?.find(({ id }) => id === current.id) ?? current,
        status: status.value,
        title: title.value,
        message: message.value,
      }
    }),
    playing: wanted,
    names,
    play,
    resume() {
      const current = station.peek()
      if (current) play(current)
    },
    pause() {
      touch()
      halt()
    },
    next: () => step(1),
    previous: () => step(-1),
    stop,
    dispose() {
      stop()
      stopVolume()
      listening.abort()
    },
  }
}
