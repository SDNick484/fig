// The words for what the radio does, the same in the player bar and in the list of stations.
import type { RadioShown } from './player'

const WORDS: Record<RadioShown['status'], string> = {
  joining: 'Joining…',
  playing: 'Playing',
  stalled: 'Trying again…',
  paused: 'Paused',
  failed: 'Failed',
}

export const statusWords = (status: RadioShown['status']): string => WORDS[status]
