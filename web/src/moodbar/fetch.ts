import { ApiError, apiBytes } from '../api/client'
import { moodColors, SYSTEM_HIGHLIGHT, type MoodbarStyle, type Rgb } from './colors'

// Fetching moodbars, and keeping their colors.

export type Moodbar =
  | { kind: 'ready'; data: Uint8Array }
  | { kind: 'pending'; retryAfterMs: number }
  | { kind: 'never' }

export const CACHE_LIMIT = 200
/** How many rows may be waiting for the server at once. */
export const ROW_LIMIT = 3
/** The least time between two repeated asks, of all rows together. */
export const ROW_GAP_MS = 250
/** The longest a row waits before it asks again. */
export const ROW_WAIT_MAX_MS = 30_000
const DEFAULT_WAIT_MS = 3000

/** `next` asks at the lower priority of the next track. Throws ApiError, but not for 404. */
export async function requestMoodbar(trackId: number, next = false): Promise<Moodbar> {
  try {
    const answer = await apiBytes(`/api/moodbar/${trackId}${next ? '?next=1' : ''}`)
    if (answer.status === 202) {
      const seconds = Number(answer.retryAfter)
      return { kind: 'pending', retryAfterMs: seconds > 0 ? seconds * 1000 : DEFAULT_WAIT_MS }
    }
    return answer.bytes.length < 3 ? { kind: 'never' } : { kind: 'ready', data: answer.bytes }
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return { kind: 'never' }
    throw error
  }
}

/** By track and style, the least recently used first. */
const cache = new Map<string, Rgb[]>()

export function cachedColors(trackId: number, style: MoodbarStyle): Rgb[] | undefined {
  const key = `${trackId}:${style}`
  const colors = cache.get(key)
  if (colors) {
    cache.delete(key)
    cache.set(key, colors)
  }
  return colors
}

export function cacheColors(trackId: number, style: MoodbarStyle, data: Uint8Array): Rgb[] {
  const colors = moodColors(data, style, SYSTEM_HIGHLIGHT)
  cache.delete(`${trackId}:${style}`)
  cache.set(`${trackId}:${style}`, colors)
  if (cache.size > CACHE_LIMIT) cache.delete(cache.keys().next().value!)
  // Rows that wait for this song show it at once, whoever fetched it.
  deliver(`${trackId}:${style}`, colors)
  return colors
}

/** Fetch the next track's colors ahead of time. It asks once, and failing does not matter. */
export async function warmMoodbar(trackId: number, style: MoodbarStyle): Promise<void> {
  if (cachedColors(trackId, style)) return
  try {
    const moodbar = await requestMoodbar(trackId, true)
    if (moodbar.kind === 'ready') cacheColors(trackId, style, moodbar.data)
  } catch {
    // The seek bar asks again when the track plays.
  }
}

/** A song that rows on screen are waiting for. Rows with the same song share it. */
interface Waiting {
  trackId: number
  style: MoodbarStyle
  rows: Set<(colors: Rgb[]) => void>
  asking: boolean
  /** How long it waited before the latest ask, or 0 before the first. */
  waitMs: number
  /** When it may ask, on the clock of performance.now(). */
  due: number
}

const songs = new Map<string, Waiting>()
let running = 0
let timer: ReturnType<typeof setTimeout> | undefined
/** When the next repeated ask may go. */
let nextRepeat = 0

/** Stop asking for a song. With none left, nothing stays behind. */
function forget(key: string): void {
  songs.delete(key)
  if (songs.size > 0) return
  clearTimeout(timer)
  document.removeEventListener('visibilitychange', schedule)
}

function deliver(key: string, colors: Rgb[]): void {
  const song = songs.get(key)
  if (!song) return
  forget(key)
  for (const show of song.rows) show(colors)
}

async function ask(key: string, song: Waiting): Promise<void> {
  song.asking = true
  running++
  let waitMs = DEFAULT_WAIT_MS
  let never = false
  try {
    const moodbar = await requestMoodbar(song.trackId, true)
    if (moodbar.kind === 'ready') cacheColors(song.trackId, song.style, moodbar.data)
    else if (moodbar.kind === 'pending') waitMs = moodbar.retryAfterMs
    else never = true
  } catch {
    // Asked again like a pending one, so a restart of the server heals by itself.
  }
  running--
  // It is gone if the colors came, here or from the seek bar.
  if (songs.get(key) === song) {
    song.asking = false
    if (never || song.rows.size === 0) forget(key)
    else {
      song.waitMs = Math.min(ROW_WAIT_MAX_MS, Math.max(waitMs, song.waitMs * 2))
      song.due = performance.now() + song.waitMs
    }
  }
  schedule()
}

/**
 * The one schedule of all waiting rows. It sends what is due, and sets the one
 * timer for what comes next. First asks go as fast as ROW_LIMIT allows, and
 * repeated ones also keep ROW_GAP_MS apart, so that they do not come in a burst.
 */
function schedule(): void {
  clearTimeout(timer)
  // The visibilitychange listener calls this again.
  if (document.visibilityState === 'hidden') return
  const now = performance.now()
  let soonest = Infinity
  // The longest due goes first, so that no row is passed over time after time.
  for (const [key, song] of [...songs].sort(([, a], [, b]) => a.due - b.due)) {
    // The end of a request calls this again.
    if (running >= ROW_LIMIT) return
    if (song.asking) continue
    const repeat = song.waitMs > 0
    const at = repeat ? Math.max(song.due, nextRepeat) : now
    if (at > now) {
      soonest = Math.min(soonest, at)
      continue
    }
    if (repeat) nextRepeat = now + ROW_GAP_MS
    void ask(key, song)
  }
  if (soonest < Infinity) timer = setTimeout(schedule, soonest - now)
}

/**
 * For a playlist row on screen: `show` gets the colors once there are any, at
 * once if they are cached. Until then the song is asked for again and again,
 * unless the server says that it has none. Call the returned function when the
 * row leaves the screen.
 */
export function watchRowColors(
  trackId: number,
  style: MoodbarStyle,
  show: (colors: Rgb[]) => void,
): () => void {
  const cached = cachedColors(trackId, style)
  if (cached) {
    show(cached)
    return () => {}
  }

  const key = `${trackId}:${style}`
  let song = songs.get(key)
  if (!song) {
    song = { trackId, style, rows: new Set(), asking: false, waitMs: 0, due: 0 }
    songs.set(key, song)
    document.addEventListener('visibilitychange', schedule)
  }
  song.rows.add(show)
  schedule()

  return () => {
    const song = songs.get(key)
    // One that is being asked for stays, for a row that comes back meanwhile.
    if (song?.rows.delete(show) && song.rows.size === 0 && !song.asking) {
      forget(key)
      schedule()
    }
  }
}

/** For tests. */
export function resetMoodbars(): void {
  cache.clear()
  for (const key of [...songs.keys()]) forget(key)
  running = 0
  nextRepeat = 0
}
