import { useEffect, useState } from 'preact/hooks'
import { SWATCHES } from './colors'
import './profiles.css'

/** A circle with the first letter. Decoration: the name goes beside it. */
export function ProfileChip({ name, color }: { name: string; color: string }) {
  return (
    <span class="fig-profiles-chip" aria-hidden="true" style={{ background: color }}>
      {Array.from(name.trim())[0]?.toUpperCase()}
    </span>
  )
}

export function SwatchPicker(props: { name: string; value: string; onPick: (color: string) => void }) {
  return (
    <fieldset class="fig-profiles-swatches">
      <legend>Color</legend>
      {SWATCHES.map((swatch) => (
        <label key={swatch.color} style={{ background: swatch.color }}>
          <input
            type="radio"
            name={props.name}
            aria-label={swatch.name}
            checked={props.value === swatch.color}
            onChange={() => props.onPick(swatch.color)}
          />
        </label>
      ))}
    </fieldset>
  )
}

/** True once `pending` has lasted 200 ms, so that quick answers do not flicker. */
export function useLate(pending: boolean): boolean {
  const [late, setLate] = useState(false)
  useEffect(() => {
    if (!pending) return
    const timer = setTimeout(() => setLate(true), 200)
    return () => {
      clearTimeout(timer)
      setLate(false)
    }
  }, [pending])
  return pending && late
}
