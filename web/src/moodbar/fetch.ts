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

/** `next` asks at the lower priority of the next track. Throws ApiError, but not for 404. */
export async function requestMoodbar(trackId: number, next = false): Promise<Moodbar> {
  try {
    const answer = await apiBytes(`/api/moodbar/${trackId}${next ? '?next=1' : ''}`)
    if (answer.status === 202) {
      const seconds = Number(answer.retryAfter)
      return { kind: 'pending', retryAfterMs: seconds > 0 ? seconds * 1000 : 3000 }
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

let running = 0
let waiting: (() => void)[] = []

function startRows(): void {
  while (running < ROW_LIMIT && waiting.length > 0) waiting.shift()!()
}

async function rowColors(
  trackId: number,
  style: MoodbarStyle,
  wanted: () => boolean,
): Promise<Rgb[] | null> {
  if (!wanted()) return null
  const cached = cachedColors(trackId, style)
  if (cached) return cached
  const moodbar = await requestMoodbar(trackId, true)
  return moodbar.kind === 'ready' ? cacheColors(trackId, style, moodbar.data) : null
}

/** Requests for rows, shared by every row that shows the same song. */
const rowRequests = new Map<string, { colors: Promise<Rgb[] | null>; wanted: (() => boolean)[] }>()

/**
 * The colors for a playlist row, or null to show nothing for now. A few rows are
 * fetched at a time, and one that is no longer `wanted` by its turn is dropped.
 */
export function loadRowColors(
  trackId: number,
  style: MoodbarStyle,
  wanted: () => boolean,
): Promise<Rgb[] | null> {
  const key = `${trackId}:${style}`
  const same = rowRequests.get(key)
  if (same) {
    same.wanted.push(wanted)
    return same.colors
  }

  const all = [wanted]
  const colors = new Promise<Rgb[] | null>((resolve) => {
    waiting.push(() => {
      running++
      void rowColors(trackId, style, () => all.some((row) => row()))
        .catch(() => null)
        .then((result) => {
          running--
          rowRequests.delete(key)
          resolve(result)
          startRows()
        })
    })
  })
  rowRequests.set(key, { colors, wanted: all })
  startRows()
  return colors
}

/** For tests. */
export function resetMoodbars(): void {
  cache.clear()
  rowRequests.clear()
  waiting = []
  running = 0
}
