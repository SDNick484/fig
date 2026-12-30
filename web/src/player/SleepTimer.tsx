import { MoonIcon } from '../ui/icons'
import { Menu } from '../ui/Menu'
import { inUse } from './inUse'
import type { Sleep } from './sleep'
import { player } from './store'
import './SleepTimer.css'

const MINUTES = [15, 30, 45, 60]

const inWords = (sleep: NonNullable<Sleep>) =>
  sleep === 'song' ? 'Stops after this song' : `Stops in ${sleep} min`

/** Sets the sleep timer. The button is lit, and its name says when the music stops. */
export function SleepMenu() {
  const sleep = player.sleep.value
  const items = [
    ...MINUTES.map((minutes) => ({
      label: `${minutes} minutes`,
      onSelect: () => player.setSleep(minutes),
    })),
    // Radio has no end of a song to wait for.
    ...(inUse.value?.controls.radio.value
      ? []
      : [
          {
            label: sleep === 'song' ? 'End of this song ✓' : 'End of this song',
            onSelect: () => player.setSleep('song'),
            disabled: !player.shown.value,
          },
        ]),
    ...(sleep === null ? [] : [{ label: 'Turn off', onSelect: () => player.setSleep(null) }]),
  ]
  return (
    <Menu
      label={sleep === null ? 'Sleep timer' : `Sleep timer: ${inWords(sleep).toLowerCase()}`}
      class={`fig-icon-button fig-player-mode${sleep === null ? '' : ' fig-player-on'}`}
      items={items}
    >
      <MoonIcon />
    </Menu>
  )
}

/** When the music stops, beside the position. It is short, so that the title keeps its room. */
export function SleepLeft() {
  const sleep = player.sleep.value
  if (sleep === null) return null
  return (
    <span class="fig-sleep-left" role="img" aria-label={inWords(sleep)}>
      <MoonIcon />
      {sleep === 'song' ? 'Last song' : `${sleep} min`}
    </span>
  )
}
