import type { Repeat, Shuffle } from '../playlist/working'
import { RepeatIcon, RepeatOneIcon, ShuffleIcon } from '../ui/icons'
import { Menu } from '../ui/Menu'
import { showToast } from '../ui/Toast'
import { inUse } from './inUse'
import { SleepMenu } from './SleepTimer'
import { player } from './store'
import './PlayerBar.css'
import '../playlist/dynamic.css'

const SHUFFLE: Record<Shuffle, string> = {
  off: 'Shuffle off',
  tracks: 'Shuffle songs',
  albums: 'Shuffle albums',
}
const REPEAT: Record<Repeat, string> = {
  off: 'Repeat off',
  track: 'Repeat song',
  album: 'Repeat album',
  playlist: 'Repeat playlist',
}

const ENDLESS = 'Shuffle is off, because an endless playlist follows the order of its rules.'

function modes<T extends string>(
  names: Record<T, string>,
  offered: T[],
  current: T,
  choose: (mode: T) => void,
) {
  return offered.map((mode) => ({
    label: mode === current ? `${names[mode]} ✓` : names[mode],
    onSelect: () => choose(mode),
  }))
}

const look = (on: boolean) => `fig-icon-button fig-player-mode${on ? ' fig-player-on' : ''}`

/** Shuffle, repeat, and the sleep timer: in the player bar, and on the phone in the playlist's footer. */
export function PlayModes() {
  const { shuffle, repeat, dynamic } = player.working.value
  // A live program has nothing to shuffle or repeat.
  if (inUse.value?.controls.radio.value) return <SleepMenu />
  return (
    <>
      {dynamic ? (
        // Not `disabled`: such a button takes no tap, and could not say why on a touch screen.
        <button
          type="button"
          class={`${look(false)} fig-dynamic-off`}
          aria-label={ENDLESS}
          title={ENDLESS}
          aria-disabled="true"
          onClick={() => showToast(ENDLESS)}
        >
          <ShuffleIcon />
        </button>
      ) : (
        <Menu
          label={SHUFFLE[shuffle]}
          class={look(shuffle !== 'off')}
          items={modes(SHUFFLE, ['off', 'tracks', 'albums'], shuffle, (mode) =>
            player.dispatch({ type: 'setShuffle', shuffle: mode }),
          )}
        >
          <ShuffleIcon />
        </Menu>
      )}
      <Menu
        label={REPEAT[repeat]}
        class={look(repeat !== 'off')}
        items={modes(
          REPEAT,
          dynamic ? ['off', 'track'] : ['off', 'track', 'album', 'playlist'],
          repeat,
          (mode) => player.dispatch({ type: 'setRepeat', repeat: mode }),
        )}
      >
        {repeat === 'track' ? <RepeatOneIcon /> : <RepeatIcon />}
      </Menu>
      <SleepMenu />
    </>
  )
}
