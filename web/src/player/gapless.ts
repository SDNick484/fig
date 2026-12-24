// The next track, ready in a second audio element, so that it can start where the current one ends.

/** With less of the current track left than this, the start of the next one is timed. */
export const TIMED_FROM_S = 0.6
/** A timer that fires with more than this left was early, as after a seek or a stall. */
export const EARLY_S = 0.03
/** The old track is cut off this long after the next one has started, if it has not ended. */
const LEAVE_MS = 250

const HAVE_FUTURE_DATA = 3

/**
 * Only on computers. On a locked phone or tablet a second element may stay silent, and that is
 * worse than a gap. docs/playback-lab.md, case 4, is the test that decides it for a device.
 */
export function twoPlayersWork({ userAgent, maxTouchPoints }: Pick<Navigator, 'userAgent' | 'maxTouchPoints'>): boolean {
  if (/Android|iPhone|iPad|iPod|Mobile/.test(userAgent)) return false
  // An iPad says that it is a Mac, but no Mac has a touch screen.
  return !(userAgent.includes('Macintosh') && maxTouchPoints > 1)
}

/** These say how long they are. */
const EXACT = ['audio/flac', 'audio/mp4', 'audio/wav']

export const lengthIsExact = (mime: string) => EXACT.includes(mime)

/**
 * Whether the length that a browser gives for this file can be trusted to the millisecond. An MP3
 * says how long it is in its first frame, or not at all, and then the browser guesses.
 */
export async function fileLengthIsExact(file: Blob, mime: string): Promise<boolean> {
  if (mime !== 'audio/mpeg') return lengthIsExact(mime)
  const read = async (from: number, to: number) => new Uint8Array(await file.slice(from, to).arrayBuffer())
  const text = (bytes: Uint8Array) => String.fromCharCode(...bytes)
  try {
    const head = await read(0, 10)
    let start = 0
    if (text(head.subarray(0, 3)) === 'ID3' && head.length === 10) {
      // Four bytes of seven bits each.
      start = 10 + head.subarray(6).reduce((size, byte) => size * 128 + (byte & 127), 0)
    }
    return /Xing|Info|VBRI/.test(text(await read(start, start + 256)))
  } catch {
    return false
  }
}

export interface GaplessOptions {
  spare: HTMLAudioElement
  revokeObjectURL: (url: string) => void
  timers: {
    setTimeout: (callback: () => void, ms: number) => number
    clearTimeout: (id: number) => void
  }
}

/** Two elements that take turns. The engine plays one, and this looks after the other. */
export interface Gapless {
  /** Opens this blob URL in the spare element, or empties it. */
  prepare(blobUrl: string | null): void
  /** The spare element could start this one at once. */
  ready(blobUrl: string | null): boolean
  /**
   * Hands over the spare element. `old` plays its last moment, is then emptied, and is the
   * spare one from here on. `oldBlobUrl` is released with it.
   */
  swap(old: HTMLAudioElement, oldBlobUrl: string | null): HTMLAudioElement
  /** Silences the old track now, whatever is left of it. */
  silence(): void
}

export function createGapless({ spare: first, revokeObjectURL, timers }: GaplessOptions): Gapless {
  let spare = first
  let prepared: string | null = null
  /** The spare element still has the old track. */
  let leaving: { blobUrl: string | null; timer: number } | null = null
  /** Asked for while the old track was still leaving. */
  let waiting: string | null = null

  function empty(): void {
    spare.pause()
    spare.removeAttribute('src')
    // Without this the element keeps the file in memory.
    spare.load()
  }

  function open(blobUrl: string): void {
    prepared = blobUrl
    spare.preload = 'auto'
    spare.src = blobUrl
  }

  function silence(): void {
    if (!leaving) return
    const { blobUrl, timer } = leaving
    leaving = null
    timers.clearTimeout(timer)
    empty()
    if (blobUrl) revokeObjectURL(blobUrl)
    const next = waiting
    waiting = null
    if (next) open(next)
  }

  return {
    prepare(blobUrl) {
      if (leaving) {
        waiting = blobUrl
        return
      }
      if (blobUrl === prepared) return
      if (blobUrl) {
        open(blobUrl)
      } else {
        prepared = null
        empty()
      }
    },
    ready: (blobUrl) =>
      blobUrl !== null && blobUrl === prepared && !spare.error && spare.readyState >= HAVE_FUTURE_DATA,
    swap(old, oldBlobUrl) {
      const next = spare
      spare = old
      prepared = null
      leaving = { blobUrl: oldBlobUrl, timer: timers.setTimeout(silence, LEAVE_MS) }
      return next
    },
    silence,
  }
}
