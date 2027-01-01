// What can be done with a node or a track, and dragging it onto the playlist.
import { ApiError } from '../api/client'
import { commands } from '../player/commands'
import type { Action } from '../ui/AddActions'
import { showToast } from '../ui/Toast'
import { trackIds, type View } from './store'

/** What the playlist accepts on a drop: a JSON array of track ids. */
export const DRAG_TYPE = 'application/x-fig-tracks'

/** A node, by its path, or one track. */
export type Target = { path: readonly string[] } | { trackId: number }

export const tracks = (count: number) => (count === 1 ? '1 track' : `${count} tracks`)

// One after another, so the playlist gets them in the order they were asked for.
let last: Promise<void> = Promise.resolve()

export function run(view: View, target: Target, action: Action): void {
  const found =
    'trackId' in target ? Promise.resolve([target.trackId]) : trackIds(view.query, target.path)
  found.catch(() => {}) // Handled below, in its turn.
  last = last.then(async () => {
    try {
      const ids = await found
      commands.current[action](ids)
      if (action === 'append') showToast(`Appended ${tracks(ids.length)}`)
      if (action === 'playNext') showToast(`Playing next: ${tracks(ids.length)}`)
      if (action === 'queue') showToast(`Queued ${tracks(ids.length)}`)
      if (action === 'replace') {
        const undo = typeof commands.current.undo === 'function'
        showToast(
          'Replaced the playlist',
          undo ? { label: 'Undo', run: () => commands.current.undo?.() } : undefined,
        )
      }
    } catch (error) {
      showToast(error instanceof ApiError ? error.message : 'Something went wrong')
    }
  })
}

// A drag must have its data the moment it starts, so a node's ids are fetched on
// the press. null while they are on the way. Kept for one tree, by its top level,
// which stays while levels are added to it and is new after a scan.
let pressed = { root: null as unknown, ids: new Map<string, number[] | null>() }

export function prepareDrag(view: View, path: readonly string[]): void {
  if (pressed.root !== view.root) pressed = { root: view.root, ids: new Map() }
  const { ids: known } = pressed
  const key = JSON.stringify(path)
  if (known.has(key)) return
  known.set(key, null)
  trackIds(view.query, path).then(
    (ids) => known.set(key, ids),
    () => known.delete(key), // The next press tries again.
  )
}

export function startDrag(event: DragEvent, view: View, target: Target): void {
  const known = pressed.root === view.root ? pressed.ids : undefined
  const ids = 'trackId' in target ? [target.trackId] : known?.get(JSON.stringify(target.path))
  dragTracks(event, ids)
}

/** Puts track ids on a drag that is starting. Without ids yet, there is no drag. */
export function dragTracks(event: DragEvent, ids: readonly number[] | null | undefined): void {
  if (!ids || !event.dataTransfer) {
    event.preventDefault()
    showToast('Still getting the tracks. Drag again in a moment.')
    return
  }
  event.dataTransfer.setData(DRAG_TYPE, JSON.stringify(ids))
  event.dataTransfer.effectAllowed = 'copy'
}
