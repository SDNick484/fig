// The tree, as one virtual list of the rows that are visible in it.
import type { TargetedKeyboardEvent, TargetedMouseEvent } from 'preact'
import { useMemo, useRef, useState } from 'preact/hooks'
import type { Track } from '../api/types'
import { coverUrl } from '../covers/coverVersion'
import { coversOpen } from '../layout/panes'
import { AddActions } from '../ui/AddActions'
import { ChevronIcon } from '../ui/icons'
import { VirtualList } from '../ui/VirtualList'
import { prepareDrag, run, startDrag, type Target } from './actions'
import { loadNode, opened, setOpen, type CollectionNode, type Entry, type View } from './store'

const ROW = 40

type Row =
  | { kind: 'divider'; key: string; label: string }
  | {
      kind: 'node'
      key: string
      path: string[]
      node: CollectionNode
      open: boolean
      cover: boolean
    }
  | { kind: 'track'; key: string; depth: number; track: Track }
  | { kind: 'loading'; key: string; depth: number }
  | { kind: 'error'; key: string; path: string[]; depth: number; message: string }

/** The visible rows, from the top. Only the top level has letter dividers. */
export function visibleRows(view: View, open: ReadonlySet<string>): Row[] {
  const rows: Row[] = []
  const walk = (nodes: CollectionNode[], above: string[]) => {
    const depth = above.length
    const group = view.query.group[depth]
    let divider = ''
    for (const node of nodes) {
      const path = [...above, node.key]
      const key = JSON.stringify(path)
      if (depth === 0 && node.divider && node.divider !== divider) {
        divider = node.divider
        rows.push({ kind: 'divider', key: `d${key}`, label: divider })
      }
      const isOpen = open.has(key)
      rows.push({
        kind: 'node',
        key: `n${key}`,
        path,
        node,
        open: isOpen,
        cover: group === 'album' || group === 'yearAlbum',
      })
      const entry: Entry | undefined = isOpen ? view.children.get(key) : undefined
      if (entry?.state === 'nodes') walk(entry.nodes, path)
      else if (entry?.state === 'tracks') {
        for (const track of entry.tracks) {
          rows.push({ kind: 'track', key: `t${key}${track.id}`, depth: depth + 1, track })
        }
      } else if (entry?.state === 'loading' && entry.slow) {
        rows.push({ kind: 'loading', key: `l${key}`, depth: depth + 1 })
      } else if (entry?.state === 'error') {
        rows.push({ kind: 'error', key: `e${key}`, path, depth: depth + 1, message: entry.message })
      }
    }
  }
  walk(view.root, [])
  return rows
}

const rowKey = (row: Row) => row.key
const isDivider = (row: Row) => row.kind === 'divider'
const indent = (depth: number) => ({ paddingLeft: `${8 + depth * 18}px` })

// Covers the server does not have, so that scrolling back does not ask again.
const noCover = new Set<string>()

function Cover({ id }: { id: number | null }) {
  const [failed, setFailed] = useState<string | null>(null)
  // By URL, so that a new cover version is asked for again.
  const url = id === null ? null : coverUrl(id, 64)
  if (url === null || failed === url || noCover.has(url)) {
    return <span class="fig-collection-cover" aria-hidden="true" />
  }
  return (
    <img
      class="fig-collection-cover"
      src={url}
      alt=""
      loading="lazy"
      draggable={false}
      onError={() => {
        noCover.add(url)
        setFailed(url)
      }}
    />
  )
}

interface ItemProps {
  view: View
  row: Row & { kind: 'node' | 'track' }
  active: boolean
  /** The kind of pointer that last pressed a row. */
  pointer: { current: string }
}

function Item({ view, row, active, pointer }: ItemProps) {
  const target: Target = row.kind === 'node' ? { path: row.path } : { trackId: row.track.id }
  const label = row.kind === 'node' ? row.node.label : row.track.title
  // A node that shows a cover is an album.
  const albumOf = row.kind === 'node' && row.cover ? row.node.coverTrackId : null
  // Whether the node was open before the click that may turn into a double-click.
  const before = useRef(false)

  const onClick = (event: TargetedMouseEvent<HTMLDivElement>) => {
    // The second click of a double-click or double tap does not toggle again.
    if (row.kind !== 'node' || event.detail > 1) return
    before.current = row.open
    setOpen(row.path, !row.open)
  }
  const onDblClick = () => {
    if (pointer.current === 'touch') return
    if (row.kind === 'node') setOpen(row.path, before.current)
    run(view, target, 'append')
  }
  const onKeyDown = (event: TargetedKeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Enter') {
      event.preventDefault()
      run(view, target, 'append')
    } else if (event.key === ' ' && row.kind === 'node') {
      event.preventDefault()
      setOpen(row.path, !row.open)
    }
  }

  return (
    <div class="fig-collection-row">
      <div
        class="fig-collection-main"
        style={indent(row.kind === 'node' ? row.path.length - 1 : row.depth)}
        role={row.kind === 'node' ? 'button' : undefined}
        aria-expanded={row.kind === 'node' ? row.open : undefined}
        tabIndex={row.kind === 'node' ? -1 : undefined}
        draggable
        onPointerDown={(event) => {
          pointer.current = event.pointerType
          if (row.kind === 'node' && event.pointerType === 'mouse' && event.button === 0) {
            prepareDrag(view, row.path)
          }
        }}
        onDragStart={(event) => {
          if (pointer.current === 'mouse') startDrag(event, view, target)
          else event.preventDefault()
        }}
        onClick={onClick}
        onDblClick={onDblClick}
        onKeyDown={onKeyDown}
      >
        {row.kind === 'node' ? (
          <>
            <ChevronIcon class="fig-collection-twist" />
            {row.cover && <Cover id={row.node.coverTrackId} />}
            <span class="fig-collection-label">{label}</span>{' '}
            <span class="fig-collection-count">{row.node.trackCount}</span>
          </>
        ) : (
          <span class="fig-collection-label">
            {row.track.trackNo !== null && (
              <span class="fig-collection-number">{row.track.trackNo}</span>
            )}
            {label}
          </span>
        )}
      </div>
      <AddActions
        name={label}
        menuLabel={`More for ${label}`}
        tabIndex={active ? 0 : -1}
        onAction={(action) => run(view, target, action)}
        more={
          albumOf === null
            ? undefined
            : [{ label: 'Change cover', onSelect: () => (coversOpen.value = { trackId: albumOf }) }]
        }
      />
    </div>
  )
}

export function Tree({ view }: { view: View }) {
  const open = view.auto ?? opened.value
  const rows = useMemo(() => visibleRows(view, open), [view, open])
  const pointer = useRef('mouse')

  const onKeyDown = (event: TargetedKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
    if (event.altKey || event.ctrlKey || event.metaKey) return
    const at = (event.target as HTMLElement).closest<HTMLElement>('[data-index]')
    const row = at ? rows[Number(at.dataset.index)] : undefined
    if (row?.kind !== 'node') return
    event.preventDefault()
    const to = event.key === 'ArrowRight'
    if (row.open !== to) setOpen(row.path, to)
  }

  return (
    <div class="fig-collection-tree" onKeyDown={onKeyDown}>
      <VirtualList
        // A new tree starts at its own place, not where the last one was.
        key={view.id}
        label="Collection tree"
        items={rows}
        rowHeight={ROW}
        rowKey={rowKey}
        skip={isDivider}
        initialScrollTop={view.scrollTop}
        onScroll={(top) => (view.scrollTop = top)}
        onActivate={(row) => {
          if (row.kind === 'node') run(view, { path: row.path }, 'append')
          if (row.kind === 'track') run(view, { trackId: row.track.id }, 'append')
        }}
        renderRow={(row, _index, active) => {
          switch (row.kind) {
            case 'divider':
              return (
                <div class="fig-collection-divider" role="heading" aria-level={3}>
                  {row.label}
                </div>
              )
            case 'loading':
              return (
                <p class="fig-collection-note" style={indent(row.depth)}>
                  Loading…
                </p>
              )
            case 'error':
              return (
                <div class="fig-collection-note" style={indent(row.depth)}>
                  <span class="fig-collection-label">{row.message}</span>
                  <button type="button" class="fig-button" onClick={() => void loadNode(row.path)}>
                    Retry
                  </button>
                </div>
              )
            default:
              return <Item view={view} row={row} active={active} pointer={pointer} />
          }
        }}
      />
    </div>
  )
}
