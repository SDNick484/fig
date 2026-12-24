import { useRef } from 'preact/hooks'
import { StarIcon } from './icons'

export interface StarsProps {
  /** 0 to 10, in half stars, or null when not rated. */
  value: number | null
  /** Without it, the stars only show. */
  onChange?: (value: number | null, by: 'tap' | 'key') => void
  label?: string
  /**
   * They are part of a list or a menu, which keeps the keys and the clicks that mean something
   * to it. A double-click is one rating there, so that it does not take away what it gave.
   */
  inline?: boolean
  /** 0 by default. Null leaves the focus to what is around them. */
  tabIndex?: number | null
}

/** Narrower stars than this, in all, are too small for a finger to choose between halves. */
const HALVES_FROM = 120

const words = (value: number | null) => (value === null ? 'Not rated' : `${value / 2} of 5 stars`)

export function Stars({ value, onChange, label = 'Rating', inline = false, tabIndex = 0 }: StarsProps) {
  const pointer = useRef('')
  const stars = [0, 1, 2, 3, 4].map((star) => (
    <span key={star}>
      <StarIcon />
      <span
        class="fig-star-fill"
        style={{ width: `${Math.max(0, Math.min(2, (value ?? 0) - star * 2)) * 50}%` }}
      >
        <StarIcon />
      </span>
    </span>
  ))

  if (!onChange) {
    return (
      <span class="fig-stars" role="img" aria-label={words(value)}>
        {stars}
      </span>
    )
  }

  return (
    <span
      class="fig-stars"
      data-editable
      role="slider"
      tabIndex={tabIndex ?? undefined}
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={10}
      aria-valuenow={value ?? 0}
      aria-valuetext={words(value)}
      onPointerDown={(event) => void (pointer.current = event.pointerType)}
      onClick={(event) => {
        if (inline && (event.ctrlKey || event.metaKey || event.shiftKey)) return
        event.stopPropagation()
        if (inline && event.detail > 1) return
        const box = event.currentTarget.getBoundingClientRect()
        const step = pointer.current === 'touch' && box.width < HALVES_FROM ? 2 : 1
        const at = Math.ceil((((event.clientX - box.left) / box.width) * 10) / step) * step
        const chosen = Math.max(step, Math.min(10, at))
        // Tapping the rating again takes it away, as there is no other touch way.
        onChange(chosen === value ? null : chosen, 'tap')
      }}
      onDblClick={(event) => event.stopPropagation()}
      onKeyDown={(event) => {
        const now = value ?? 0
        const to: Record<string, number | null> = {
          ArrowRight: Math.min(10, now + 1),
          ArrowLeft: Math.max(0, now - 1),
          Delete: null,
          Backspace: null,
        }
        if (!inline) {
          Object.assign(to, { ArrowUp: to.ArrowRight, ArrowDown: to.ArrowLeft, Home: 0, End: 10 })
        }
        const next = to[event.key]
        if (next === undefined) return
        event.preventDefault()
        event.stopPropagation()
        onChange(next, 'key')
      }}
    >
      {stars}
    </span>
  )
}
