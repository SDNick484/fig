// Which row plays next and before, and how shuffle builds the play order.
import type { Row, Shuffle, TrackLookup, Working } from './working'

const RESTART_AFTER_MS = 5000

const trackIds = (rows: Row[]): Map<string, number> => new Map(rows.map((row) => [row.key, row.trackId]))

/** Only a track known to be missing is skipped. */
function playability(rows: Row[], info: TrackLookup): (key: string) => boolean {
  const ids = trackIds(rows)
  return (key) => info(ids.get(key)!)?.missing !== true
}

/** Null for a track that is not loaded yet or has no album. */
function albumOf(trackId: number, info: TrackLookup): string | null {
  const track = info(trackId)
  return track?.album ? `${track.albumArtist}\u0000${track.album}` : null
}

/** The next row: the queue, then the play order, then the repeat mode. */
export function peekNext(w: Working, info: TrackLookup, reason: 'ended' | 'button'): string | null {
  if (reason === 'ended' && w.stopAfter !== null && w.stopAfter === w.current) return null
  const playable = playability(w.rows, info)
  const queued = w.queue.find(playable)
  if (queued !== undefined) return queued
  if (reason === 'ended' && w.repeat === 'track' && w.current !== null && playable(w.current)) return w.current

  const at = w.place === null ? -1 : w.order.indexOf(w.place)
  const after = w.order.slice(at + 1)
  const upToPlace = w.order.slice(0, at + 1)
  if (w.repeat === 'album' && w.current !== null && at >= 0) {
    const ids = trackIds(w.rows)
    const album = albumOf(ids.get(w.order[at]!)!, info)
    if (album !== null) {
      const inAlbum = (key: string) => playable(key) && albumOf(ids.get(key)!, info) === album
      const found = after.find(inAlbum) ?? upToPlace.find(inAlbum)
      if (found !== undefined) return found
    }
  }
  return after.find(playable) ?? (w.repeat === 'playlist' ? (upToPlace.find(playable) ?? null) : null)
}

/** True when `key` starts a new round of a repeating shuffled playlist. */
export function playsAfterWrap(w: Working, key: string, info: TrackLookup): boolean {
  if (w.shuffle === 'off' || w.repeat !== 'playlist' || w.place === null) return false
  const playable = playability(w.rows, info)
  const at = w.order.indexOf(w.place)
  return !w.order.slice(at + 1).some(playable) && w.order.find(playable) === key
}

/** Above 5 seconds the row starts again. Otherwise the row played before it. */
export function previous(w: Working, positionMs: number): { row: string; restart: boolean } | null {
  if (w.current !== null && positionMs > RESTART_AFTER_MS) return { row: w.current, restart: true }
  // Removed rows have already left the history.
  const row = [...w.history].reverse().find((key) => key !== w.current)
  if (row !== undefined) return { row, restart: false }
  return w.current === null ? null : { row: w.current, restart: true }
}

function shuffle<T>(items: T[], random: () => number): T[] {
  const out = [...items]
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(random() * (i + 1))
    ;[out[i], out[j]] = [out[j]!, out[i]!]
  }
  return out
}

/** Mixes two lists at random, each keeping its own order. */
function interleave<T>(a: T[], b: T[], random: () => number): T[] {
  const out: T[] = []
  let i = 0
  let j = 0
  while (i < a.length || j < b.length) {
    const left = a.length - i
    if (random() * (left + b.length - j) < left) out.push(a[i++]!)
    else out.push(b[j++]!)
  }
  return out
}

/** The album of a row, or the row itself when it has none, so that it stands alone. */
function groupOf(row: Row, info: TrackLookup): string {
  return albumOf(row.trackId, info) ?? row.key
}

function groups(rows: Row[], info: TrackLookup): Map<string, Row[]> {
  const out = new Map<string, Row[]>()
  for (const row of rows) {
    const name = groupOf(row, info)
    const group = out.get(name)
    if (group) group.push(row)
    else out.set(name, [row])
  }
  return out
}

/** Disc, then track number. Rows without a track number go last, as they were. */
function inAlbumOrder(rows: Row[], info: TrackLookup): Row[] {
  const position = (row: Row) => {
    const track = info(row.trackId)
    return (track?.discNo ?? 1) * 100000 + (track?.trackNo ?? 99999)
  }
  return [...rows].sort((a, b) => position(a) - position(b))
}

/** A new play order, starting with `current` if there is one. */
export function shuffledOrder(
  rows: Row[],
  current: string | null,
  mode: Shuffle,
  info: TrackLookup,
  random: () => number,
): string[] {
  if (mode !== 'albums') {
    const rest = shuffle(rows.map((row) => row.key).filter((key) => key !== current), random)
    return current === null ? rest : [current, ...rest]
  }
  let head: Row[] = []
  let tail: Row[] = []
  const others: Row[][] = []
  for (const group of groups(rows, info).values()) {
    const album = inAlbumOrder(group, info)
    const at = album.findIndex((row) => row.key === current)
    if (at < 0) others.push(album)
    else {
      // What comes after the current track follows it. What came before ends the round.
      head = album.slice(at)
      tail = album.slice(0, at)
    }
  }
  const order = head.map((row) => row.key)
  for (const album of shuffle(others, random)) for (const row of album) order.push(row.key)
  for (const row of tail) order.push(row.key)
  return order
}

/** The shuffled order with appended rows mixed in after the place. */
export function mergeShuffled(
  w: Working,
  rows: Row[],
  added: Row[],
  info: TrackLookup,
  random: () => number,
): string[] {
  const from = w.place === null ? 0 : w.order.indexOf(w.place) + 1
  const played = w.order.slice(0, from)
  const upcoming = w.order.slice(from)
  if (w.shuffle === 'tracks') {
    return played.concat(interleave(upcoming, shuffle(added.map((row) => row.key), random), random))
  }

  const byKey = new Map(rows.map((row) => [row.key, row]))
  const runs: { name: string; rows: Row[] }[] = []
  for (const key of upcoming) {
    const row = byKey.get(key)!
    const name = groupOf(row, info)
    const last = runs.at(-1)
    if (last?.name === name) last.rows.push(row)
    else runs.push({ name, rows: [row] })
  }
  const firstRun = new Map<string, { name: string; rows: Row[] }>()
  for (const run of runs) if (!firstRun.has(run.name)) firstRun.set(run.name, run)
  const playing = w.place === null ? undefined : byKey.get(w.place)
  const playingName = playing && groupOf(playing, info)
  const fresh: { name: string; rows: Row[] }[] = []
  for (const [name, group] of groups(added, info)) {
    const run = firstRun.get(name)
    if (run) run.rows = inAlbumOrder(run.rows.concat(group), info)
    else if (name === playingName) runs.unshift({ name, rows: inAlbumOrder(group, info) })
    else fresh.push({ name, rows: inAlbumOrder(group, info) })
  }
  // The rest of the album that is playing stays next.
  const keep = runs[0]?.name === playingName ? 1 : 0
  const mixed = runs.slice(0, keep).concat(interleave(runs.slice(keep), shuffle(fresh, random), random))
  // Plain loops: flatMap is several times slower over thousands of rows.
  for (const run of mixed) for (const row of run.rows) played.push(row.key)
  return played
}
