import { batch, effect, signal } from '@preact/signals'
import { api, ApiError, profileId } from '../api/client'
import type { Track, TrackStats } from '../api/types'
import { showToast } from '../ui/Toast'

// What this page knows about the chosen profile's statistics, shared by every
// pane that shows a track. Show a track's numbers with statsOf(track).

/** The newest statistics the server has sent, per track id. */
export const latestStats = signal<ReadonlyMap<number, TrackStats>>(new Map())

/** Ratings chosen here that the server has not answered yet. */
const pending = signal<ReadonlyMap<number, number | null>>(new Map())

let clock = 0
let forgotten = 0 // Answers asked for before this belong to another profile.
const updated = new Map<number, number>() // When the entry of latestStats was asked for.
const chosen = new Map<number, number>() // The last rating chosen, by time.
const sending = new Map<number, Promise<void>>()

// Statistics are per profile.
effect(() => {
  void profileId.value
  forgotten = ++clock
  updated.clear()
  chosen.clear()
  sending.clear()
  latestStats.value = new Map()
  pending.value = new Map()
})

/** The track's statistics, with anything newer that this page has learned. */
export function statsOf(track: Track): TrackStats {
  const known = latestStats.value.get(track.id) ?? track.stats
  const rating = pending.value.get(track.id)
  return rating === undefined ? known : { ...known, rating }
}

/** Take this before asking for tracks, and give it to noteStats with the answer. */
export function statsMark(): number {
  return ++clock
}

/** Remember the statistics of fetched tracks, unless newer ones are already here. */
export function noteStats(tracks: readonly Track[], mark: number): void {
  if (mark < forgotten) return
  const next = new Map(latestStats.peek())
  for (const track of tracks) {
    if ((updated.get(track.id) ?? 0) > mark) continue
    updated.set(track.id, mark)
    next.set(track.id, track.stats)
  }
  latestStats.value = next
}

function withPending(trackId: number, rating: number | null | undefined): void {
  const next = new Map(pending.peek())
  if (rating === undefined) next.delete(trackId)
  else next.set(trackId, rating)
  pending.value = next
}

/**
 * Rate a track, from 0 to 10, or null to take the rating away. It shows at once,
 * and goes back with a message if the server refuses. One request at a time is
 * sent per track, so that the last choice is the one the server keeps.
 */
export function setRating(trackId: number, rating: number | null): Promise<void> {
  const asked = ++clock
  chosen.set(trackId, asked)
  withPending(trackId, rating)

  const current = () => asked > forgotten && chosen.get(trackId) === asked
  const send = async () => {
    if (!current()) return // Another choice, or another profile, has taken over.
    try {
      const stats = await api<TrackStats>(`/api/tracks/${trackId}/rating`, {
        method: 'PUT',
        body: { rating },
      })
      if (asked < forgotten) return
      batch(() => {
        updated.set(trackId, ++clock)
        latestStats.value = new Map(latestStats.peek()).set(trackId, stats)
        if (current()) withPending(trackId, undefined)
      })
    } catch (error) {
      if (!current()) return
      withPending(trackId, undefined)
      showToast(`The rating was not saved. ${error instanceof ApiError ? error.message : ''}`.trim())
    }
  }

  const before = sending.get(trackId)
  const sent = before ? before.then(send) : send()
  sending.set(trackId, sent)
  return sent
}
