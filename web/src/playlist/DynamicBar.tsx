// What an endless list says about itself, and what can be done with it as a whole.
import { player } from '../player/store'
import { Menu } from '../ui/Menu'
import { placeAt } from './dynamic'
import './dynamic.css'

interface DynamicBarProps {
  onStop: () => void
  onGoBack: () => void
}

/** Nothing for a normal playlist. */
export function DynamicBar({ onStop, onGoBack }: DynamicBarProps) {
  const working = player.working.value
  const { dynamic } = working
  if (dynamic === null) return null
  const upcoming = working.rows.length - 1 - placeAt(working)
  return (
    <>
      <div class="fig-dynamic-bar" role="group" aria-label="Endless playlist">
        <p>
          <span>{dynamic.name}</span>, endless
        </p>
        <button
          type="button"
          class="fig-button"
          disabled={player.refilling.value}
          onClick={() => player.refill()}
        >
          Refill
        </button>
        <button type="button" class="fig-button" onClick={onStop}>
          Stop adding
        </button>
        <Menu
          label="More for the endless playlist"
          items={[{ label: 'Go back', disabled: dynamic.before === null, onSelect: onGoBack }]}
        />
      </div>
      {player.ranOut.value && upcoming === 0 && (
        <p class="fig-dynamic-note">No other song matches, so nothing follows.</p>
      )}
    </>
  )
}
