// Keeps an endless list filled: asks the server for more songs, one request at a time.
//
// Playback never waits for it. A request that fails says nothing, and is made again when the next
// song starts and when the connection or the login is back. Whatever ends or replaces the list
// calls forget(), so that an answer still on its way is dropped.
import { batch, signal, type ReadonlySignal } from '@preact/signals'
import type { Request } from '../listening/outbox'
import { KEEP_UPCOMING, missingUpcoming, upcomingIds } from '../playlist/dynamic'
import type { Working } from '../playlist/working'

export interface EndlessOptions {
  request: Request
  owner(): number | null
  working: () => Working
  /**
   * The songs that are heard and about to be, whether they are in the list or not: the row of the
   * song that plays may have been removed by hand.
   */
  sounding(): number[]
  /** New songs for the end of the list, or in place of the upcoming ones. */
  add(trackIds: number[], refill: boolean): void
  /** Refill found no song. */
  nothing(name: string): void
  /** Refill was refused, or did not reach the server. */
  refused(message: string): void
  /** The smart playlist has been deleted. */
  gone(name: string): void
}

export interface Endless {
  /** Asks for as many songs as are missing, if any are. */
  topUp(): void
  /** Asks again if the last request failed. */
  retry(): void
  refill(): void
  /** The list has ended, or is another one now. */
  forget(): void
  readonly refilling: ReadonlySignal<boolean>
  /** The server had no song the last time it was asked. */
  readonly ranOut: ReadonlySignal<boolean>
}

function readPicks(answer: unknown): number[] {
  const { trackIds } = (answer ?? {}) as { trackIds?: unknown }
  if (Array.isArray(trackIds) && trackIds.every((id) => Number.isSafeInteger(id))) return trackIds as number[]
  throw new Error('The server sent an answer that cannot be read')
}

export function createEndless(options: EndlessOptions): Endless {
  const { working } = options
  const refilling = signal(false)
  const ranOut = signal(false)
  let token = 0
  let asking = false
  /** Something has changed since the request was made that may ask for another. */
  let again = false
  let failed = false

  function forget(): void {
    token++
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
    const { playlistId, name, recent } = w.dynamic
    // A list of similar songs. Nothing asks for those yet.
    if (playlistId === null) return
    const mine = ++token
    // Refill takes the place of a top-up that is on its way.
    again = asking
    asking = true
    failed = false
    refilling.value = refill
    // Refill replaces the upcoming songs, so nothing stands in the way of them but `recent`.
    const upcoming = [...new Set([...options.sounding(), ...(refill ? [] : upcomingIds(w))])]
    const count = refill ? KEEP_UPCOMING : missingUpcoming(w)

    let picks: number[] = []
    let error: unknown = null
    try {
      const body = { count, upcoming, recent }
      picks = readPicks(
        await options.request(`/api/smart/${playlistId}/next`, { method: 'POST', body, profileId: owner }),
      )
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
        if (status === 404 && code !== 'http_error') return options.gone(name)
        failed = true
        if (refill) options.refused(String(message))
      } else {
        // Things may have changed by hand meanwhile.
        const now = working()
        const there = new Set([...options.sounding(), ...(refill ? [] : upcomingIds(now))])
        const songs = picks.filter((id) => !there.has(id))
        ranOut.value = picks.length === 0
        const room = refill ? KEEP_UPCOMING : missingUpcoming(now)
        if (songs.length > 0 && room > 0) options.add(songs.slice(0, room), refill)
        else if (refill) options.nothing(name)
      }
      if (again) topUp()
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
    forget,
    refilling,
    ranOut,
  }
}
