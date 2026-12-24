import { useRef } from 'preact/hooks'

export interface SplitterProps {
  label: string
  width: number
  min: number
  max: number
  onResize: (width: number) => void
}

/** The dragged edge of the pane to its left. Arrow keys, Home, and End move it too. */
export function Splitter({ label, width, min, max, onResize }: SplitterProps) {
  const drag = useRef<{ x: number; width: number } | null>(null)
  const resize = (to: number) => onResize(Math.max(min, Math.min(max, Math.round(to))))
  const stop = () => {
    drag.current = null
  }
  return (
    <div
      class="fig-splitter"
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={width}
      aria-valuemin={min}
      aria-valuemax={max}
      tabIndex={0}
      onPointerDown={(event) => {
        if (event.button > 0) return
        event.preventDefault()
        drag.current = { x: event.clientX, width }
        event.currentTarget.setPointerCapture?.(event.pointerId)
      }}
      onPointerMove={(event) => {
        if (drag.current) resize(drag.current.width + event.clientX - drag.current.x)
      }}
      onPointerUp={stop}
      onPointerCancel={stop}
      onKeyDown={(event) => {
        const to: Record<string, number> = {
          ArrowLeft: width - 10,
          ArrowRight: width + 10,
          Home: min,
          End: max,
        }
        const next = to[event.key]
        if (next === undefined) return
        event.preventDefault()
        resize(next)
      }}
    />
  )
}
