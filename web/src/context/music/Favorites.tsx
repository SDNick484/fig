import type { Track } from '../../api/types'
import { statsOf } from '../../stats/ratings'
import { Actions, run } from './Actions'
import { useTrackDrag } from './drag'
import { length } from './format'

/** A score from 0 to 100, as a bar and a number. */
export function Score({ value }: { value: number }) {
  const score = Math.round(value)
  return (
    <span class="fig-music-score">
      <span class="fig-music-meter" aria-hidden="true">
        <span style={{ width: `${Math.max(0, Math.min(100, score))}%` }} />
      </span>
      <span>{score}</span>
    </span>
  )
}

export interface TrackRowProps {
  track: Track
  /** A line under the title. */
  by?: string
  number?: number | null
  end?: 'score' | 'length'
}

/** One track. A double click appends it, as in the collection. */
export function TrackRow({ track, by, number, end }: TrackRowProps) {
  const name = track.title || 'Unknown'
  const { score } = statsOf(track)
  const drag = useTrackDrag(() => [track.id])
  return (
    <li class="fig-row fig-music-row" onDblClick={() => void run('append', () => [track.id])}>
      {number !== undefined && <span class="fig-music-number">{number}</span>}
      <span class="fig-music-name fig-music-drag" {...drag}>
        <span dir="auto">{name}</span>
        {by !== undefined && (
          <span class="fig-music-by" dir="auto">
            {by}
          </span>
        )}
      </span>
      {end === 'score' && score !== null && <Score value={score} />}
      {end === 'length' && <span class="fig-music-by">{length(track.lengthMs)}</span>}
      <Actions name={name} ids={() => [track.id]} />
    </li>
  )
}

export interface FavoritesProps {
  title: string
  tracks: Track[]
  /** What stands beside each track, or under its title. */
  show: 'score' | 'artist'
}

/** A box of tracks, hidden when there are none. */
export function Favorites({ title, tracks, show }: FavoritesProps) {
  if (!tracks.length) return null
  return (
    <section class="fig-box" aria-label={title}>
      <h3 class="fig-box-head" dir="auto">
        {title}
      </h3>
      <ul class="fig-rows fig-music-list">
        {tracks.map((track) => (
          <TrackRow
            key={track.id}
            track={track}
            by={show === 'artist' ? track.artist || 'Unknown' : undefined}
            end={show === 'score' ? 'score' : undefined}
          />
        ))}
      </ul>
    </section>
  )
}
