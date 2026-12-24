// The columns of the playlist, and which of them this device shows.
import type { ComponentChildren } from 'preact'
import type { Track, TrackStats } from '../api/types'
import { day, length } from '../context/music/format'
import { MoodbarThumb } from '../moodbar/Thumb'
import type { MoodbarStyle } from '../moodbar/colors'
import { persistedSignal } from '../storage'
import { Stars } from '../ui/Stars'
import type { SortColumn } from './working'

export type ColumnId =
  | 'number' | 'title' | 'artist' | 'album' | 'mood' | 'rating' | 'length'
  | 'year' | 'genre' | 'score' | 'playCount' | 'lastPlayed'

export interface Cell {
  track: Track
  stats: TrackStats
  moodbarStyle: MoodbarStyle
  /** Missing while a tap on the row means something else. */
  rate?: (rating: number | null) => void
}

export interface Column {
  id: ColumnId
  label: string
  /** Its width in the grid. */
  width: string
  /** Missing for columns that cannot be sorted by. */
  sort?: SortColumn
  numeric?: boolean
  /** Number and title carry the marks and the name, so they cannot be hidden. */
  fixed?: boolean
  /** The number is drawn by the row itself. */
  cell?: (cell: Cell) => ComponentChildren
}

export const COLUMNS: readonly Column[] = [
  { id: 'number', label: '#', width: '30px', fixed: true },
  {
    id: 'title', label: 'Title', width: 'minmax(40px, 2.1fr)', sort: 'title', fixed: true,
    cell: ({ track }) => track.title,
  },
  {
    id: 'artist', label: 'Artist', width: 'minmax(40px, 1.5fr)', sort: 'artist',
    cell: ({ track }) => track.artist,
  },
  {
    id: 'album', label: 'Album', width: 'minmax(40px, 1.6fr)', sort: 'album',
    cell: ({ track }) => track.album,
  },
  {
    id: 'mood', label: 'Mood', width: 'minmax(40px, 100px)',
    cell: ({ track, moodbarStyle }) =>
      track.missing ? null : <MoodbarThumb trackId={track.id} style={moodbarStyle} />,
  },
  {
    id: 'rating', label: 'Rating', width: '82px', sort: 'rating',
    // Out of the tab order, which would get a stop for each row. The row's menu has the stars too.
    cell: ({ track, stats, rate }) => (
      <Stars
        inline
        tabIndex={null}
        label={`Rating of ${track.title || 'this track'}`}
        value={stats.rating}
        onChange={rate}
      />
    ),
  },
  {
    id: 'length', label: 'Length', width: '52px', sort: 'length', numeric: true,
    cell: ({ track }) => (track.lengthMs ? length(track.lengthMs) : ''),
  },
  { id: 'year', label: 'Year', width: '40px', sort: 'year', numeric: true, cell: ({ track }) => track.year },
  { id: 'genre', label: 'Genre', width: 'minmax(40px, 1fr)', sort: 'genre', cell: ({ track }) => track.genre },
  {
    id: 'score', label: 'Score', width: '44px', sort: 'score', numeric: true,
    cell: ({ stats }) => (stats.score === null ? '' : Math.round(stats.score)),
  },
  {
    id: 'playCount', label: 'Plays', width: '44px', sort: 'playCount', numeric: true,
    cell: ({ stats }) => stats.playCount,
  },
  {
    id: 'lastPlayed', label: 'Last played', width: '92px', sort: 'lastPlayed',
    cell: ({ stats }) => (stats.lastPlayed === null ? '' : day(stats.lastPlayed)),
  },
]

const DEFAULT: ColumnId[] = COLUMNS.slice(0, 7).map((column) => column.id)

/** The chosen columns of this device. Ids this version does not know are dropped. */
export const chosenColumns = persistedSignal<ColumnId[]>('fig.playlistColumns', DEFAULT, (value) =>
  Array.isArray(value)
    ? COLUMNS.filter((column) => value.includes(column.id)).map((column) => column.id)
    : undefined,
)

export function shownColumns(chosen: readonly ColumnId[]): Column[] {
  return COLUMNS.filter((column) => column.fixed || chosen.includes(column.id))
}

export function toggleColumn(id: ColumnId): void {
  const now = chosenColumns.peek()
  chosenColumns.value = now.includes(id) ? now.filter((other) => other !== id) : [...now, id]
}
