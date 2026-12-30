// The radio and the buttons it shares with songs, for the screens. They do not import store.ts for
// this: the tests of the screens put their own player in its place, which knows nothing of radio.
import { signal } from '@preact/signals'
import type { RadioPlayer } from '../radio/player'
import type { Controls } from './controls'

export interface InUse {
  radio: RadioPlayer
  controls: Controls
}

/** Set by store.ts. Null where there is no radio, and then the buttons are the songs'. */
export const inUse = signal<InUse | null>(null)
