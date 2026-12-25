// Keeps an endless list filled: asks the server for more songs, one request at a time. It also
// asks for the songs that Add similar songs adds, and those that make a list go on endlessly.
//
// Playback never waits for it. A request that fails says nothing, and is made again when the next
// song starts and when the connection or the login is back. Whatever ends or replaces the list
// calls forget(), so that an answer still on its way is dropped.
import { batch, signal, type ReadonlySignal } from '@preact/signals'
import type { Request } from '../listening/outbox'
import {
  ADD_SIMILAR, addRecent, inPlayOrder, KEEP_RECENT, KEEP_UPCOMING, missingUpcoming, placeAt, startingSongs,
  upcomingIds,
} from '../playlist/dynamic'
import type { Pick, TrackLookup, Working } from '../playlist/working'
import { isWhy } from './saved'

const ARTISTS = ['on', 'looking', 'off', 'disabled'] as const
/** Whether the server used similar artists: `disabled` is off for good, because providers are. */
export type Artists = (typeof ARTISTS)[number]
/** `add` is once, to the end. `start` makes the list endless. */
export type Once = 'add' | 'start'

/** The most songs that the server picks at once. */
const MOST_PICKS = 50

export interface EndlessOptions {
  request: Request
  owner(): number | null
  working: () => Working
  /**
   * The songs that are heard and about to be, whether they are in the list or not: the row of the
   * song that plays may have been removed by hand.
   */
  sounding(): number[]
  lookup: TrackLookup
  /** New songs for the end of the list, or in place of the upcoming ones. */
  add(picks: Pick[], refill: boolean): void
  /** Refill found no song. */
  nothing(name: string): void
  /** Refill was refused, or did not reach the server. */
  refused(message: string): void
  /** The smart playlist has been deleted. */
  gone(name: string): void
  /** The songs asked for with once(), maybe none. `short`: no other song fits. */
  found(how: Once, picks: Pick[], short: boolean): void
  /** The request of once() failed. */
  notFound(how: Once, message: string): void
}

export interface Endless {
  /** Asks for as many songs as are missing, if any are. */
  topUp(): void
  /** Asks again if the last request failed. */
  retry(): void
  refill(): void
  /** Asks for songs similar to those of the list. */
  once(how: Once): void
  /** The list has ended, or is another one now. */
  forget(): void
  /** Drops what has been asked for, because the list may be another one now. */
  drop(): void
  readonly refilling: ReadonlySignal<boolean>
  /** The server had no song the last time it was asked. */
  readonly ranOut: ReadonlySignal<boolean>
  /** An answer to once() is on its way. */
  readonly finding: ReadonlySignal<boolean>
  /** What the last answer for this list said about similar artists. */
  readonly artists: ReadonlySignal<Artists | null>
}

function readAnswer(answer: unknown): { picks: Pick[]; artists: Artists | null } {
  const { trackIds, reasons, artists } = (answer ?? {}) as Record<string, unknown>
  if (!Array.isArray(trackIds) || !trackIds.every((id): id is number => Number.isSafeInteger(id))) {
    throw new Error('The server sent an answer that cannot be read')
  }
  const picks = trackIds.map((trackId) => {
    const why = (reasons as Record<number, unknown> | null | undefined)?.[trackId]
    return isWhy(why) ? { trackId, why } : { trackId }
  })
  return { picks, artists: ARTISTS.find((state) => state === artists) ?? null }
}

/**
 * What must not be picked: the songs that are heard, and `rows`, each once. The new songs follow
 * the last ones, and the server keeps songs by one artist apart. So if there are more than it
 * takes, the end of the list stays, and what is heard.
 */
function notAgain(heard: number[], rows: number[]): number[] {
  const each = [...new Set([...rows].reverse())].reverse()
  const kept = new Set(each.slice(-KEEP_RECENT))
  const others = [...new Set(heard)].filter((id) => !kept.has(id))
  return [...others, ...each.slice(others.length - KEEP_RECENT)]
}

export function createEndless(options: EndlessOptions): Endless {
  const { working } = options
  const refilling = signal(false)
  const ranOut = signal(false)
  const finding = signal(false)
  const artists = signal<Artists | null>(null)
  let token = 0
  let onceToken = 0
  /** What Add similar songs has added to this list, so that it adds others the next time. */
  let added: number[] = []
  let asking = false
  /** Something has changed since the request was made that may ask for another. */
  let again = false
  let failed = false

  function forget(): void {
    drop()
    artists.value = null
    added = []
  }

  function drop(): void {
    token++
    onceToken++
    finding.value = false
    asking = false
    again = false
    failed = false
    refilling.value = false
    ranOut.value = false
  }

  function topUp(): void {
    if (asking) again = true
    else if (missingUpcoming(working()) > 0) void ask(false)
  }

  async function ask(refill: boolean): Promise<void> {
    const w = working()
    const owner = options.owner()
    if (w.dynamic === null || owner === null) return
    const { playlistId, similar, name, recent } = w.dynamic
    const mine = ++token
    // Refill takes the place of a top-up that is on its way.
    again = asking
    asking = true
    failed = false
    refilling.value = refill
    // Refill replaces the upcoming songs, so nothing stands in the way of them but `recent`.
    const upcoming = notAgain(options.sounding(), refill ? [] : upcomingIds(w))
    const count = refill ? KEEP_UPCOMING : missingUpcoming(w)

    let answer: ReturnType<typeof readAnswer> = { picks: [], artists: null }
    let error: unknown = null
    try {
      const path = similar ? '/api/similar/next' : `/api/smart/${playlistId}/next`
      const body = { count, upcoming, recent, ...similar }
      answer = readAnswer(await options.request(path, { method: 'POST', body, profileId: owner }))
    } catch (caught) {
      error = caught
    }
    if (mine !== token) return
    batch(() => {
      asking = false
      refilling.value = false
      if (error !== null) {
        const { status, code, message } = error as { status?: unknown; code?: unknown; message?: unknown }
        // A 404 without the server's own error body comes from something in between.
        if (status === 404 && code !== 'http_error' && !similar) return options.gone(name)
        failed = true
        if (refill) options.refused(String(message))
      } else {
        // Things may have changed by hand meanwhile.
        const now = working()
        const there = new Set([...options.sounding(), ...(refill ? [] : upcomingIds(now))])
        const songs = answer.picks.filter(({ trackId }) => !there.has(trackId))
        ranOut.value = answer.picks.length === 0
        artists.value = answer.artists
        const room = refill ? KEEP_UPCOMING : missingUpcoming(now)
        if (songs.length > 0 && room > 0) options.add(songs.slice(0, room), refill)
        else if (refill) options.nothing(name)
      }
      if (again) topUp()
    })
  }

  async function once(how: Once): Promise<void> {
    const w = working()
    const owner = options.owner()
    if (owner === null || w.rows.length === 0 || finding.peek()) return
    if (how === 'start' && w.dynamic !== null) return
    const mine = ++onceToken
    finding.value = true

    // An endless list plays its rows in their order, so that is where the new ones will follow.
    const placed = how === 'start' ? { ...w, ...inPlayOrder(w, options.lookup) } : w
    const rows = placed.rows.map((row) => row.trackId)
    const seeds = startingSongs(w.rows.map((row) => row.trackId))
    const upcoming = notAgain(options.sounding(), rows)
    // At least one, or nobody would know that nothing fits.
    const wanted = how === 'add' ? ADD_SIMILAR : Math.max(1, KEEP_UPCOMING - (rows.length - 1 - placeAt(placed)))
    // The server may pick songs of a list that is too long to send. They are left out below.
    const sent = new Set([...seeds, ...upcoming])
    const count = rows.every((id) => sent.has(id)) ? wanted : MOST_PICKS
    const recent = addRecent(w.dynamic?.recent ?? [], added)
    const skipped = w.dynamic?.similar?.skipped ?? []

    let answer: ReturnType<typeof readAnswer> | null = null
    let message = ''
    try {
      const body = { count, seeds, upcoming, recent, skipped }
      answer = readAnswer(await options.request('/api/similar/next', { method: 'POST', body, profileId: owner }))
    } catch (error) {
      message = String((error as { message?: unknown }).message)
    }
    if (mine !== onceToken) return
    batch(() => {
      finding.value = false
      if (answer === null) return options.notFound(how, message)
      const there = new Set([...options.sounding(), ...working().rows.map((row) => row.trackId)])
      const songs = answer.picks.filter(({ trackId }) => !there.has(trackId)).slice(0, wanted)
      options.found(how, songs, answer.picks.length < count)
      if (how === 'add') added = addRecent(added, songs.map((song) => song.trackId))
      // After the start, which makes it another list.
      artists.value = answer.artists
    })
  }

  return {
    topUp,
    retry() {
      if (asking || failed) topUp()
    },
    refill() {
      if (!refilling.peek()) void ask(true)
    },
    once: (how) => void once(how),
    forget,
    drop,
    refilling,
    ranOut,
    finding,
    artists,
  }
}
