import { StarIcon } from './icons'

export interface StarsProps {
  /** 0 to 10, in half stars, or null when not rated. */
  value: number | null
  /** Without it, the stars only show. */
  onChange?: (value: number | null) => void
}

const words = (value: number | null) => (value === null ? 'Not rated' : `${value / 2} of 5 stars`)

export function Stars({ value, onChange }: StarsProps) {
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
      tabIndex={0}
      aria-label="Rating"
      aria-valuemin={0}
      aria-valuemax={10}
      aria-valuenow={value ?? 0}
      aria-valuetext={words(value)}
      onClick={(event) => {
        event.stopPropagation()
        const box = event.currentTarget.getBoundingClientRect()
        const at = Math.ceil(((event.clientX - box.left) / box.width) * 10)
        const half = Math.max(1, Math.min(10, at))
        // Tapping the rating again takes it away, as there is no other touch way.
        onChange(half === value ? null : half)
      }}
      onDblClick={(event) => event.stopPropagation()}
      onKeyDown={(event) => {
        const now = value ?? 0
        const to: Record<string, number | null> = {
          ArrowRight: Math.min(10, now + 1),
          ArrowUp: Math.min(10, now + 1),
          ArrowLeft: Math.max(0, now - 1),
          ArrowDown: Math.max(0, now - 1),
          Home: 0,
          End: 10,
          Delete: null,
          Backspace: null,
        }
        const next = to[event.key]
        if (next === undefined) return
        event.preventDefault()
        event.stopPropagation()
        onChange(next)
      }}
    >
      {stars}
    </span>
  )
}
