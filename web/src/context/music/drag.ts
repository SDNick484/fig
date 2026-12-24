// Dragging from the Music tab to the playlist, as from the collection tree: by
// mouse only, so that a finger always scrolls.
import { useRef } from 'preact/hooks'
import { dragTracks } from '../../collection/actions'

/** The props of something that can be dragged. `ids` gives its track ids. */
export function useTrackDrag(ids: () => number[] | Promise<number[]>) {
  const pointer = useRef('mouse')
  const known = useRef<number[] | null>(null)
  return {
    draggable: true,
    onPointerDown: (event: PointerEvent) => {
      pointer.current = event.pointerType
      if (event.pointerType !== 'mouse' || event.button !== 0) return
      // A drag must have its data the moment it starts, so ids that have to be
      // fetched are fetched on the first press, and kept while the row is there.
      if (known.current) return
      const found = ids()
      if (Array.isArray(found)) known.current = found
      else
        found.then(
          (all) => (known.current = all),
          () => {}, // The next press tries again.
        )
    },
    onDragStart: (event: DragEvent) => {
      if (pointer.current === 'mouse') dragTracks(event, known.current)
      else event.preventDefault()
    },
  }
}
