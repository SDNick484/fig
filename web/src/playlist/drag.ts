// Moving rows with a pointer. HTML drag and drop works poorly on iOS, so it is not used here.
import type { RefObject } from 'preact'
import { useEffect, useRef, useState } from 'preact/hooks'

/** Nearer to the top or bottom edge than this, the list scrolls. */
const EDGE = 48
const STEP = 12
const EVERY_MS = 30
/** A mouse that has moved less than this has only clicked. */
const SLOP = 5

export interface Drag {
  keys: string[]
  /** The rows go before the row at this index, or to the end if it is the count. */
  target: number
}

interface Options {
  /** The element around the list. */
  body: RefObject<HTMLElement>
  list: RefObject<HTMLElement>
  rowHeight: number
  count: number
  drop: (keys: string[], target: number) => void
}

/** The place between rows nearest to the height `y` on the screen. */
export function placeAt(y: number, list: HTMLElement | null, rowHeight: number, count: number): number {
  if (!list) return count
  const from = y - list.getBoundingClientRect().top + list.scrollTop
  return Math.max(0, Math.min(count, Math.round(from / rowHeight)))
}

export function useRowDrag(options: Options) {
  const [drag, setDrag] = useState<Drag | null>(null)
  const latest = useRef(options)
  latest.current = options
  const stop = useRef<() => void>(() => {})
  /** The click that ends a drag means nothing. */
  const dragged = useRef(false)
  useEffect(() => () => stop.current(), [])

  /** Call on pointerdown. `keys` move once the pointer does. */
  function start(event: PointerEvent, keys: string[], slop = SLOP): void {
    stop.current()
    const { pointerId, clientY: startY } = event
    let y = startY
    let moving: Drag | null = null
    let timer: ReturnType<typeof setInterval> | undefined

    const aim = () => {
      const { list, rowHeight, count } = latest.current
      moving = { keys, target: placeAt(y, list.current, rowHeight, count) }
      setDrag(moving)
    }
    const scroll = () => {
      const list = latest.current.list.current
      if (!list) return
      const box = list.getBoundingClientRect()
      const by = y < box.top + EDGE ? -STEP : y > box.bottom - EDGE ? STEP : 0
      if (!by) return
      list.scrollTop += by
      aim()
    }
    const move = (next: PointerEvent) => {
      if (next.pointerId !== pointerId) return
      y = next.clientY
      if (!moving) {
        if (Math.abs(y - startY) < slop) return
        dragged.current = true
        // The row under the finger may scroll out of the page, so the list takes the pointer.
        latest.current.body.current?.setPointerCapture?.(pointerId)
        timer = setInterval(scroll, EVERY_MS)
      }
      aim()
    }
    const up = (next: PointerEvent) => {
      if (next.pointerId !== pointerId) return
      const done = moving
      end()
      if (done) latest.current.drop(done.keys, done.target)
    }
    const cancel = (next: PointerEvent) => {
      if (next.pointerId === pointerId) end()
    }
    const escape = (next: KeyboardEvent) => {
      if (next.key === 'Escape') end()
    }
    const end = () => {
      clearInterval(timer)
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      window.removeEventListener('pointercancel', cancel)
      window.removeEventListener('keydown', escape)
      setDrag(null)
    }
    dragged.current = false
    stop.current = end
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    window.addEventListener('pointercancel', cancel)
    window.addEventListener('keydown', escape)
  }

  return { drag, start, dragged }
}
