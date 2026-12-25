// The sleep timer: when the music is to stop by itself. The player does the stopping.
import { signal, type ReadonlySignal } from '@preact/signals'
import type { Timers } from '../listening/outbox'

const MINUTE_MS = 60_000

/** The minutes left, `song` when the song that is heard is the last one, or null when it is off. */
export type Sleep = number | 'song' | null

export interface SleepOptions {
  /** The time in milliseconds since 1970. It moves when the clock of the device is set. */
  now: () => number
  /** Milliseconds that only ever go forward. They can stand still while the device sleeps. */
  steady: () => number
  timers: Timers
  /** Time has passed: call check(). A locked tablet may do this late, or never. */
  onTimer: () => void
}

export interface SleepTimer {
  readonly state: ReadonlySignal<Sleep>
  /** Starts it with this many minutes, or as `song`. Null turns it off. */
  set(choice: Sleep): void
  /**
   * Looks at the clock. When the time is up, the song that plays is the last one, and the answer
   * is true. If nothing plays, the timer is over.
   */
  check(playing: boolean): boolean
}

export function createSleep({ now, steady, timers, onTimer }: SleepOptions): SleepTimer {
  const state = signal<Sleep>(null)
  let running: { ms: number; now: number; steady: number } | null = null
  let timer: unknown = null

  function stopTimer(): void {
    if (timer !== null) timers.clear(timer)
    timer = null
  }

  /** Whichever clock has moved further counts, so neither one can hold the timer up. */
  function left({ ms, ...start }: NonNullable<typeof running>): number {
    return ms - Math.max(now() - start.now, steady() - start.steady)
  }

  function check(playing: boolean): boolean {
    if (!running) return false
    stopTimer()
    const ms = left(running)
    if (ms <= 0) {
      running = null
      state.value = playing ? 'song' : null
      return playing
    }
    const minutes = Math.ceil(ms / MINUTE_MS)
    state.value = minutes
    // Until the number changes. A timer may fire a little early.
    timer = timers.set(onTimer, Math.max(1, ms - (minutes - 1) * MINUTE_MS))
    return false
  }

  return {
    state,
    set(choice) {
      stopTimer()
      running = typeof choice === 'number' ? { ms: choice * MINUTE_MS, now: now(), steady: steady() } : null
      if (running) check(false)
      else state.value = choice
    },
    check,
  }
}
