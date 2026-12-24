import type { Repeat, Shuffle } from '../playlist/working'
import { RepeatIcon, RepeatOneIcon, ShuffleIcon } from '../ui/icons'
import { Menu } from '../ui/Menu'
import { player } from './store'
import './PlayerBar.css'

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

function modes<T extends string>(names: Record<T, string>, current: T, choose: (mode: T) => void) {
  return (Object.entries(names) as [T, string][]).map(([mode, name]) => ({
    label: mode === current ? `${name} ✓` : name,
    onSelect: () => choose(mode),
  }))
}

const look = (on: boolean) => `fig-icon-button fig-player-mode${on ? ' fig-player-on' : ''}`

/** Shuffle and repeat: in the player bar, and on the phone in the playlist's footer. */
export function PlayModes() {
  const { shuffle, repeat } = player.working.value
  return (
    <>
      <Menu
        label={SHUFFLE[shuffle]}
        class={look(shuffle !== 'off')}
        items={modes(SHUFFLE, shuffle, (mode) => player.dispatch({ type: 'setShuffle', shuffle: mode }))}
      >
        <ShuffleIcon />
      </Menu>
      <Menu
        label={REPEAT[repeat]}
        class={look(repeat !== 'off')}
        items={modes(REPEAT, repeat, (mode) => player.dispatch({ type: 'setRepeat', repeat: mode }))}
      >
        {repeat === 'track' ? <RepeatOneIcon /> : <RepeatIcon />}
      </Menu>
    </>
  )
}
