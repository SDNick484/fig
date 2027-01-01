// The working playlist: its rows, and everything that edits them.
import type { TargetedDragEvent } from 'preact'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks'
import { profileId } from '../api/client'
import type { Track } from '../api/types'
import { DRAG_TYPE } from '../collection/actions'
import { length } from '../context/music/format'
import { layoutKind } from '../layout/panes'
import { PlayModes } from '../player/PlayModes'
import { player, tracks } from '../player/store'
import { currentProfile } from '../profiles/current'
import { useLate } from '../profiles/parts'
import { setRating, statsOf } from '../stats/ratings'
import { Menu, type MenuItem } from '../ui/Menu'
import { useElementSize } from '../ui/useElementSize'
import { VirtualList } from '../ui/VirtualList'
import { chosenColumns, shownColumns } from './columns'
import { placeAt, useRowDrag } from './drag'
import { placeAt as startedAt } from './dynamic'
import { DynamicBar } from './DynamicBar'
import { Header, SortMenu, type Sorted } from './Header'
import { Row, type RowActions } from './Row'
import { SaveControls } from './SaveControls'
import { ArtistsLine, WhySheet } from './Similar'
import type { Action, Row as PlaylistRow, SortColumn } from './working'
import './playlist.css'

/** Narrower than this, a row has two lines. */
const TWO_LINES_UNDER = 700
const ROW = 40
const TALL_ROW = 52

const SORTED_BY: Record<SortColumn, string> = {
  title: 'title', artist: 'artist', album: 'album', genre: 'genre', year: 'year',
  length: 'length', rating: 'rating', score: 'score', playCount: 'plays', lastPlayed: 'last played',
}

const rowKey = (row: PlaylistRow) => row.key
const counted = (n: number) => (n === 1 ? '1 track' : `${n} tracks`)

function duration(ms: number): string {
  const minutes = Math.round(ms / 60_000)
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  const words = (n: number, unit: string) => `${n} ${unit}${n === 1 ? '' : 's'}`
  if (!hours) return ms > 0 && minutes === 0 ? length(ms) : words(minutes, 'minute')
  return rest ? `${words(hours, 'hour')} ${words(rest, 'minute')}` : words(hours, 'hour')
}

function matches(track: Track | undefined, words: string[]): boolean {
  if (!track) return false
  const { title, artist, albumArtist, album, genre, composer, year } = track
  const text = [title, artist, albumArtist, album, genre, composer, year].join('\n').toLocaleLowerCase()
  return words.every((word) => text.includes(word))
}

/** An edit that can be undone, with a message that offers it. */
function undoable(action: Action, message: string): void {
  const before = player.working.peek()
  player.dispatch(action)
  if (player.working.peek() !== before) player.offerUndo(message)
}

const remove = (keys: string[]) =>
  undoable({ type: 'remove', keys }, `Removed ${counted(keys.length)}`)

/** Moves the rows one place, as a block. */
function step(keys: string[], by: -1 | 1): void {
  const { rows } = player.working.peek()
  const moving = new Set(keys)
  const staying = (row: PlaylistRow) => !moving.has(row.key)
  // The first row that stays above the block, or the second that stays below it.
  const block = rows.map((row) => moving.has(row.key))
  const edge = by < 0 ? block.indexOf(true) : block.lastIndexOf(true)
  if (edge < 0) return
  let before: string | null
  if (by < 0) before = (rows.slice(0, edge).reverse().find(staying) ?? rows[0]!).key
  else before = rows.slice(edge + 1).filter(staying)[1]?.key ?? null
  player.dispatch({ type: 'move', keys, before })
}

export function PlaylistPane() {
  const profile = profileId.value
  // What is selected, filtered, or asked belongs to one listener.
  return <Pane key={profile ?? 0} />
}

function Pane() {
  const working = player.working.value
  const { rows, current } = working
  const known = tracks.all.value
  const [filter, setFilter] = useState('')
  const [selection, setSelection] = useState<ReadonlySet<string> | null>(null)
  /** What Add similar songs has selected, for as long as nobody changes the selection. */
  const [added, setAdded] = useState<ReadonlySet<string> | null>(null)
  const [explained, setExplained] = useState<PlaylistRow | null>(null)
  const [dropAt, setDropAt] = useState<number | null>(null)
  const pane = useRef<HTMLElement>(null)
  const body = useRef<HTMLDivElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const anchor = useRef<string | null>(null)
  const pointer = useRef('mouse')
  const size = useElementSize(pane)
  const twoLines = size !== null && size.width > 0 && size.width < TWO_LINES_UNDER
  const rowHeight = twoLines ? TALL_ROW : ROW

  const words = useMemo(() => filter.toLocaleLowerCase().split(/\s+/).filter(Boolean), [filter])
  const filtered = words.length > 0
  const visible = useMemo(
    () => (filtered ? rows.filter((row) => matches(known.get(row.trackId), words)) : rows),
    [rows, known, words, filtered],
  )
  const places = useMemo(() => new Map(rows.map((row, i) => [row.key, i])), [rows])
  const queue = useMemo(() => new Map(working.queue.map((key, i) => [key, i + 1])), [working.queue])
  const total = useMemo(
    () => rows.reduce((sum, row) => sum + (known.get(row.trackId)?.lengthMs ?? 0), 0),
    [rows, known],
  )

  // In an endless list, the rows up to `started` are the played ones and the current one.
  const endless = working.dynamic !== null
  const started = endless ? startedAt(working) : -1
  const isPlayed = (index: number) => index < started || (index === started && current === null)
  /** The first place among the shown rows where something new may go. */
  const firstPlace = () => {
    const first = visible.findIndex((row) => places.get(row.key)! > started)
    return first < 0 ? visible.length : first
  }

  // Once the added rows are gone, by Remove or by Undo, their selection goes too.
  const over = selection !== null && selection === added && !rows.some((row) => added.has(row.key))
  const selecting = selection !== null && rows.length > 0 && !over
  /** The selected rows that are shown, in playlist order. */
  const chosen = useMemo(
    () => (selection ? visible.filter((row) => selection.has(row.key)).map(rowKey) : []),
    [visible, selection],
  )

  const drag = useRowDrag({
    body,
    list,
    rowHeight,
    count: visible.length,
    drop: (keys, target) => {
      player.dispatch({ type: 'move', keys, before: visible[target]?.key ?? null })
    },
  })

  const select = (key: string, range: boolean) => {
    const next = new Set(selection)
    const from = range && anchor.current !== null ? visible.findIndex((r) => r.key === anchor.current) : -1
    if (from >= 0) {
      const to = visible.findIndex((r) => r.key === key)
      for (const row of visible.slice(Math.min(from, to), Math.max(from, to) + 1)) next.add(row.key)
    } else {
      if (!next.delete(key)) next.add(key)
      anchor.current = key
    }
    setSelection(next)
  }

  const canStep = (index: number, by: -1 | 1) => {
    if (index + by < 0 || index + by >= rows.length) return false
    // The song that plays stays, and an upcoming one does not go above it.
    return !endless || (index !== started && (by > 0 || index !== started + 1))
  }

  const actions: RowActions = {
    pointerDown(key, event) {
      pointer.current = event.pointerType
      drag.dragged.current = false
      if (event.button > 0) return
      const target = event.target as HTMLElement
      const handle = target.closest('[data-handle]') !== null
      // A finger elsewhere on the row scrolls. A mouse may drag the row itself.
      if (!handle && (event.pointerType !== 'mouse' || target.closest('button, .fig-menu-anchor, [role="slider"]'))) return
      const keys = selection?.has(key) ? chosen : [key]
      // The song that plays divides an endless list, and stays where it is.
      if (filtered || (keys.length === 1 && places.get(key) === started)) return
      event.preventDefault()
      drag.start(event, keys, handle ? 0 : undefined)
    },
    click(key, event) {
      if (drag.dragged.current) return
      const target = event.target as HTMLElement
      if (target.closest('[data-handle]')) return
      if (selecting) select(key, event.shiftKey)
      else if (event.ctrlKey || event.metaKey || event.shiftKey) {
        anchor.current = key
        setSelection(new Set([key]))
      } else if (pointer.current !== 'mouse') player.playRow(key)
    },
    doubleClick(key) {
      if (!selecting && !drag.dragged.current && pointer.current === 'mouse') player.playRow(key)
    },
    contextMenu(event) {
      if (pointer.current !== 'mouse') return
      event.preventDefault()
      event.currentTarget.querySelector<HTMLElement>('[aria-haspopup]')?.click()
    },
    menu(key, index) {
      const row = rows[index]
      const track = known.get(row?.trackId ?? 0)
      const rate = (rating: number | null) => track && void setRating(track.id, rating)
      const items: MenuItem[] = [
        {
          label: 'Play next',
          onSelect: () => player.dispatch({ type: 'queueNext', keys: [key] }),
        },
        {
          label: queue.has(key) ? 'Unqueue' : 'Queue',
          onSelect: () => player.dispatch({ type: 'toggleQueue', keys: [key] }),
        },
        {
          label: working.stopAfter === key ? 'Stop after this track ✓' : 'Stop after this track',
          onSelect: () =>
            player.dispatch({ type: 'setStopAfter', key: working.stopAfter === key ? null : key }),
        },
        ...(track ? [{ label: 'Rate', rating: statsOf(track).rating, onRate: rate }] : []),
        {
          label: 'Select',
          onSelect: () => {
            anchor.current = key
            setSelection(new Set(selection).add(key))
          },
        },
        { label: 'Move up', disabled: filtered || !canStep(index, -1), onSelect: () => step([key], -1) },
        {
          label: 'Move down',
          disabled: filtered || !canStep(index, 1),
          onSelect: () => step([key], 1),
        },
        ...(row?.why ? [{ label: 'Why this song?', onSelect: () => setExplained(row) }] : []),
        { label: 'Remove', onSelect: () => remove([key]) },
      ]
      return items
    },
  }

  // Sorting. The arrow stays for as long as the rows are as the sort left them.
  const [sorting, setSorting] = useState<(Sorted & { rows: PlaylistRow[] }) | null>(null)
  const sorted = sorting?.rows === rows ? sorting : null
  const sort = (by: SortColumn) => {
    const descending = sorted?.by === by && !sorted.descending
    undoable({ type: 'sort', by, descending }, `Sorted by ${SORTED_BY[by]}`)
    setSorting({ by, descending, rows: player.working.peek().rows })
  }

  // The list follows the song, unless the listener has scrolled away from the one before.
  const followed = useRef<string | null>(null)
  const shown = size === null || size.width > 0
  useEffect(() => {
    const element = list.current
    if (!element || !shown || current === null || followed.current === current) return
    const before = followed.current
    followed.current = current
    const height = element.clientHeight || 600
    const top = element.scrollTop
    const was = before === null ? -1 : visible.findIndex((row) => row.key === before)
    if (was >= 0 && ((was + 1) * rowHeight <= top || was * rowHeight >= top + height)) return
    const at = visible.findIndex((row) => row.key === current)
    if (at < 0 || (at * rowHeight >= top && (at + 1) * rowHeight <= top + height)) return
    element.scrollTop = Math.max(0, at * rowHeight - Math.floor(height / 3))
    // Only a new song, or the pane coming into view, moves the list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current, shown])

  const finding = player.findingSimilar.value
  const findingLate = useLate(finding)
  const addSimilar = () =>
    player.addSimilar((keys) => {
      const chosen = new Set(keys)
      // A filter could hide them, and Remove takes out only what is shown.
      setFilter('')
      setSelection(chosen)
      setAdded(chosen)
      anchor.current = keys[0] ?? null
    })
  // They are at the end, which may be far below.
  useLayoutEffect(() => {
    const at = rows.findIndex((row) => added?.has(row.key))
    if (at >= 0 && list.current) list.current.scrollTop = at * rowHeight - rowHeight
    // Only when songs have been added.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [added])
  const listItems: MenuItem[] = [
    { label: 'Add similar songs', disabled: finding || rows.length === 0, onSelect: addSimilar },
  ]
  if (!endless) {
    listItems.push({
      label: 'Keep playing similar songs',
      disabled: finding || rows.length === 0,
      onSelect: () => player.keepSimilar(),
    })
  }

  // Tracks dragged here from the collection.
  const offered = (event: TargetedDragEvent<HTMLDivElement>) =>
    event.dataTransfer !== null && Array.from(event.dataTransfer.types).includes(DRAG_TYPE)
  const onDragOver = (event: TargetedDragEvent<HTMLDivElement>) => {
    if (!offered(event)) return
    event.preventDefault()
    event.dataTransfer!.dropEffect = 'copy'
    setDropAt(placeAt(event.clientY, list.current, rowHeight, visible.length))
  }
  const onDrop = (event: TargetedDragEvent<HTMLDivElement>) => {
    if (!offered(event)) return
    event.preventDefault()
    setDropAt(null)
    let ids: unknown
    try {
      ids = JSON.parse(event.dataTransfer!.getData(DRAG_TYPE))
    } catch {
      return
    }
    if (!Array.isArray(ids) || !ids.every((id): id is number => Number.isInteger(id))) return
    const at = placeAt(event.clientY, list.current, rowHeight, visible.length)
    player.dispatch({ type: 'insert', trackIds: ids, before: visible[at]?.key ?? null })
  }

  const columns = shownColumns(chosenColumns.value)
  const widths = twoLines
    ? ['44px', 'minmax(0, 1fr)', '52px']
    : columns.map((column) => (column.id === 'number' && selecting ? '50px' : column.width))
  const template = [...(selecting ? ['40px'] : []), ...widths, '40px'].join(' ')
  const moodbarStyle = currentProfile.value?.settings.moodbarStyle ?? 'normal'
  // Where the rows will be. Played ones may move among themselves.
  const amongPlayed = drag.drag?.keys.some((key) => places.get(key)! < started) ?? false
  const aimed = drag.drag?.target ?? dropAt
  const line = aimed === null || started < 0 || amongPlayed ? aimed : Math.max(aimed, firstPlace())
  const unqueued = chosen.filter((key) => !queue.has(key))

  return (
    <section
      ref={pane}
      class="fig-pane fig-playlist"
      aria-label="Playlist"
      onKeyDown={(event) => {
        if (event.key === 'Escape' && !event.defaultPrevented) setSelection(null)
      }}
    >
      <SaveControls
        narrow={twoLines}
        onClear={() => undoable({ type: 'clear' }, 'Cleared the playlist')}
        menu={<Menu label="More for the playlist" items={listItems} />}
      >
        <input
          type="search"
          class="fig-playlist-filter"
          aria-label="Filter the playlist"
          placeholder="Filter"
          value={filter}
          onInput={(event) => setFilter(event.currentTarget.value)}
        />
        {twoLines && <SortMenu sorted={sorted} onSort={sort} />}
      </SaveControls>
      <DynamicBar
        onStop={() => undoable({ type: 'stopDynamic' }, 'Stopped adding songs')}
        onGoBack={() => undoable({ type: 'goBack' }, 'Went back to the earlier playlist')}
      />
      {findingLate && (
        <p class="fig-playlist-note" role="status">
          Looking for similar songs…
        </p>
      )}
      {filtered && (
        <p class="fig-playlist-note">
          {visible.length} of {counted(rows.length)} shown. Clear the filter to move rows.
        </p>
      )}
      {selecting && (
        <div class="fig-playlist-tools" role="toolbar" aria-label="Selected rows">
          <span>{chosen.length} selected</span>
          <button
            type="button"
            class="fig-button"
            disabled={!chosen.length}
            onClick={() => player.dispatch({ type: 'queueNext', keys: chosen })}
          >
            Play next
          </button>
          <button
            type="button"
            class="fig-button"
            disabled={!chosen.length}
            onClick={() =>
              player.dispatch({ type: 'toggleQueue', keys: unqueued.length ? unqueued : chosen })
            }
          >
            {chosen.length && !unqueued.length ? 'Unqueue' : 'Queue'}
          </button>
          <button
            type="button"
            class="fig-button"
            disabled={filtered || !chosen.length}
            onClick={() => step(chosen, -1)}
          >
            Move up
          </button>
          <button
            type="button"
            class="fig-button"
            disabled={filtered || !chosen.length}
            onClick={() => step(chosen, 1)}
          >
            Move down
          </button>
          <button type="button" class="fig-button" disabled={!chosen.length} onClick={() => remove(chosen)}>
            Remove
          </button>
          <button type="button" class="fig-button" onClick={() => setSelection(null)}>
            Done
          </button>
        </div>
      )}
      {!twoLines && rows.length > 0 && (
        <Header
          columns={columns}
          template={template}
          handles={selecting}
          sorted={sorted}
          onSort={sort}
        />
      )}
      <div
        ref={body}
        class="fig-playlist-body"
        data-testid="playlist-body"
        onDragOver={onDragOver}
        onDragLeave={(event) => {
          if (!body.current?.contains(event.relatedTarget as Node | null)) setDropAt(null)
        }}
        onDrop={onDrop}
      >
        {rows.length === 0 ? (
          <p class="fig-empty">
            {endless
              ? 'Nothing is here. Refill asks for more songs.'
              : 'The playlist is empty. Add music from the collection.'}
          </p>
        ) : visible.length === 0 ? (
          <p class="fig-empty">No rows match the filter.</p>
        ) : (
          <VirtualList
            items={visible}
            rowHeight={rowHeight}
            label="Playlist tracks"
            rowKey={rowKey}
            containerRef={list}
            onScroll={() => dropAt !== null && setDropAt(null)}
            onActivate={(row) => (selecting ? select(row.key, false) : player.playRow(row.key))}
            renderRow={(row) => (
              <Row
                rowKey={row.key}
                index={places.get(row.key)!}
                track={known.get(row.trackId)}
                columns={columns}
                template={template}
                twoLines={twoLines}
                moodbarStyle={moodbarStyle}
                current={row.key === current}
                played={row.key !== current && isPlayed(places.get(row.key)!)}
                queued={queue.get(row.key) ?? 0}
                stopAfter={row.key === working.stopAfter}
                selecting={selecting}
                selected={selecting && selection.has(row.key)}
                actions={actions}
              />
            )}
          />
        )}
        {line !== null && rows.length > 0 && (
          <div
            class="fig-playlist-drop"
            data-testid="drop-line"
            data-index={line}
            style={{ top: `${line * rowHeight - (list.current?.scrollTop ?? 0)}px` }}
          />
        )}
      </div>
      <ArtistsLine />
      <footer class="fig-playlist-footer" data-below-toast>
        {layoutKind.value === 'phone' && <PlayModes />}
        <span>{counted(rows.length)}</span>
        <span>{duration(total)}</span>
      </footer>
      {explained && <WhySheet row={explained} onClose={() => setExplained(null)} />}
    </section>
  )
}
