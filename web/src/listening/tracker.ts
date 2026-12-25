// Decides when a listen is a play or a skip (spec 6.3). The thresholds are those of
// docs/reference-survey.md, "Statistics and score". Heard time is actual listening, so
// unlike the reference a seek neither adds to it nor resets it.
import type { PlayEvent } from '../api/types'

const MIN_PLAY_MS = 31_000
const MAX_PLAY_MS = 240_000
const SKIP_MARGIN_MS = 5000
// The first timeupdate comes a little after the start, so a track hardly longer than the
// time it needs would otherwise not count when it is heard to the end.
const END_SLACK_MS = 1000

export interface ListenTrackerOptions {
  emit(event: PlayEvent): void
  /** The time in milliseconds since 1970. */
  now(): number
  /** Fills the array with random bytes, as crypto.getRandomValues does. */
  random(bytes: Uint8Array<ArrayBuffer>): void
}

interface Listen {
  trackId: number
  /** 0 when not known. */
  lengthMs: number
  heardMs: number
  counted: boolean
  /** What the last tick said. */
  last: { positionMs: number; at: number; playing: boolean } | null
  /** When the sound first moved, in milliseconds since 1970. Null until the listen plays. */
  startedMs: number | null
}

const known = (ms: number): boolean => Number.isFinite(ms) && ms > 0

export class ListenTracker {
  private listen: Listen | null = null

  constructor(private readonly options: ListenTrackerOptions) {}

  /** A new listen, also when it is the same track again. */
  start(trackId: number, lengthMs: number): void {
    this.listen = {
      trackId,
      lengthMs: known(lengthMs) ? lengthMs : 0,
      heardMs: 0,
      counted: false,
      last: null,
      startedMs: null,
    }
  }

  /**
   * Called on each timeupdate. `browserLengthMs` is the length the audio element reports,
   * which replaces the one from the tag.
   */
  tick(positionMs: number, playing: boolean, browserLengthMs?: number): void {
    const listen = this.listen
    if (!listen) return
    if (browserLengthMs !== undefined && known(browserLengthMs)) listen.lengthMs = browserLengthMs
    this.advance(listen, positionMs, playing)
    // A short track counts only when it ends.
    if (listen.lengthMs && listen.lengthMs < MIN_PLAY_MS) return
    if (listen.heardMs >= needed(listen.lengthMs)) this.countPlay(listen)
  }

  /** The track played to its end. */
  ended(): void {
    const listen = this.listen
    if (!listen) return
    // The stretch up to the end, in case no tick reported it.
    if (listen.lengthMs) this.advance(listen, listen.lengthMs, false)
    const length = listen.lengthMs || (listen.last?.positionMs ?? 0)
    if (length < MIN_PLAY_MS || listen.heardMs >= needed(length) - END_SLACK_MS) {
      this.countPlay(listen)
    }
    this.listen = null
  }

  /** The listener moved on from this position before the end. True if it counts as a play even so. */
  leave(positionMs: number): boolean {
    const listen = this.listen
    if (!listen) return false
    this.tick(positionMs, false)
    this.listen = null
    const { lengthMs, heardMs, counted } = listen
    if (counted || !lengthMs || !Number.isFinite(positionMs)) return counted
    if (heardMs > SKIP_MARGIN_MS && lengthMs - positionMs > SKIP_MARGIN_MS) {
      this.emit(listen, 'skip', Math.min(1, Math.max(0, positionMs / lengthMs)))
    }
    return false
  }

  private advance(listen: Listen, positionMs: number, playing: boolean): void {
    if (!Number.isFinite(positionMs)) return
    const at = this.options.now()
    const last = listen.last
    if (last?.playing) {
      // The smaller of the two: a seek moves the position faster than time passes, and a
      // stall or background throttling lets time pass without the position or the ticks.
      const gain = Math.min(positionMs - last.positionMs, at - last.at)
      listen.heardMs += Math.max(0, gain)
    }
    if (playing && listen.startedMs === null) {
      // The sound was at the last position heard before this tick, and moved from there.
      // Without an earlier tick, it is taken to have started at this one.
      // No more than the time that passed, because a seek also moves the position.
      const moved = last ? Math.min(positionMs - last.positionMs, at - last.at) : 0
      listen.startedMs = Math.max(0, at - Math.max(0, moved))
    }
    listen.last = { positionMs, at, playing }
  }

  private countPlay(listen: Listen): void {
    if (listen.counted) return
    listen.counted = true
    this.emit(listen, 'play', 1)
  }

  private emit(listen: Listen, kind: PlayEvent['kind'], fraction: number): void {
    const bytes = new Uint8Array(16)
    this.options.random(bytes)
    const id = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
    const at = Math.floor(this.options.now() / 1000)
    const event: PlayEvent = { id, trackId: listen.trackId, kind, fraction, at }
    if (listen.startedMs !== null) event.startedAt = Math.floor(listen.startedMs / 1000)
    this.options.emit(event)
  }
}

function needed(lengthMs: number): number {
  if (!lengthMs) return MAX_PLAY_MS
  return Math.min(MAX_PLAY_MS, Math.max(MIN_PLAY_MS, lengthMs / 2))
}
