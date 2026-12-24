// One row of the playlist. It says what was done to it, and the pane decides what that means.
import type { TargetedMouseEvent, TargetedPointerEvent } from 'preact'
import type { Track } from '../api/types'
import { length } from '../context/music/format'
import type { MoodbarStyle } from '../moodbar/colors'
import { setRating, statsOf } from '../stats/ratings'
import { DragHandleIcon, StopAfterIcon } from '../ui/icons'
import { Menu, type MenuItem } from '../ui/Menu'
import type { Column } from './columns'

export interface RowActions {
  pointerDown: (key: string, event: TargetedPointerEvent<HTMLElement>) => void
  click: (key: string, event: TargetedMouseEvent<HTMLElement>) => void
  doubleClick: (key: string) => void
  contextMenu: (event: TargetedMouseEvent<HTMLElement>) => void
  menu: (key: string, index: number) => MenuItem[]
}

export interface RowProps {
  rowKey: string
  /** Its place in the whole playlist, from 0. */
  index: number
  /** Undefined until it has been fetched. */
  track: Track | undefined
  columns: readonly Column[]
  template: string
  twoLines: boolean
  moodbarStyle: MoodbarStyle
  current: boolean
  /** It has had its turn in an endless list. */
  played: boolean
  /** Its place in the queue from 1, or 0. */
  queued: number
  stopAfter: boolean
  selecting: boolean
  selected: boolean
  actions: RowActions
}

function Mark({ index, queued, stopAfter }: Pick<RowProps, 'index' | 'queued' | 'stopAfter'>) {
  if (!queued && !stopAfter) return <>{index + 1}</>
  return (
    <>
      {queued > 0 && (
        <span class="fig-playlist-queued" role="img" aria-label={`Queued, number ${queued}`}>
          {queued}
        </span>
      )}
      {stopAfter && (
        <span class="fig-playlist-stop" role="img" aria-label="Stops after this track">
          <StopAfterIcon />
        </span>
      )}
    </>
  )
}

export function Row(props: RowProps) {
  const { rowKey, index, track, columns, twoLines, current, selecting, selected, actions } = props
  const stats = track && statsOf(track)
  const name = track?.title || `row ${index + 1}`
  const classes = ['fig-playlist-row', 'fig-playlist-grid']
  if (twoLines) classes.push('fig-playlist-two')
  if (current) classes.push('fig-current')
  if (props.played) classes.push('fig-dynamic-played')
  if (track?.missing) classes.push('fig-dim')
  if (selected) classes.push('fig-playlist-selected')

  const cell = (column: Column) =>
    track &&
    stats &&
    column.cell?.({
      track,
      stats,
      moodbarStyle: props.moodbarStyle,
      rate: selecting ? undefined : (rating) => void setRating(track.id, rating),
    })
  const title = !track ? (
    <span class="fig-playlist-loading" role="img" aria-label="Loading" />
  ) : track.missing ? (
    <>
      {track.title || 'Missing track'}
      <span class="fig-visually-hidden"> (missing)</span>
    </>
  ) : (
    track.title
  )
  const mark = (
    <span class="fig-playlist-mark">
      {selecting && (
        <input type="checkbox" checked={selected} tabIndex={-1} aria-label={`Select ${name}`} />
      )}
      <Mark index={index} queued={props.queued} stopAfter={props.stopAfter} />
    </span>
  )

  return (
    <div
      class={classes.join(' ')}
      style={{ gridTemplateColumns: props.template }}
      aria-current={current ? 'true' : undefined}
      onPointerDown={(event) => actions.pointerDown(rowKey, event)}
      onClick={(event) => actions.click(rowKey, event)}
      onDblClick={() => actions.doubleClick(rowKey)}
      onContextMenu={actions.contextMenu}
    >
      {selecting && (
        <button type="button" class="fig-playlist-handle" data-handle aria-label={`Drag ${name}`}>
          <DragHandleIcon />
        </button>
      )}
      {mark}
      {twoLines ? (
        <>
          <span class="fig-playlist-lines">
            <span>{title}</span>
            <span class="fig-playlist-by">{track?.artist}</span>
          </span>
          <span class="fig-playlist-numeric">{track?.lengthMs ? length(track.lengthMs) : ''}</span>
        </>
      ) : (
        columns.slice(1).map((column) => (
          <span key={column.id} class={column.numeric ? 'fig-playlist-numeric' : undefined}>
            {column.id === 'title' ? title : cell(column)}
          </span>
        ))
      )}
      <Menu label={`Actions for ${name}`} items={actions.menu(rowKey, index)} />
    </div>
  )
}
