// The words for what the radio does, the same in the player bar and in the list of stations.
import type { Station } from '../api/types'
import type { RadioShown } from './player'

const WORDS: Record<RadioShown['status'], string> = {
  joining: 'Joining…',
  playing: 'Playing',
  stalled: 'Trying again…',
  paused: 'Paused',
  failed: 'Failed',
}

export const statusWords = (status: RadioShown['status']): string => WORDS[status]

const KINDS = { mp3: 'MP3', aac: 'AAC', other: '' }

/** A station's kind of sound and bit rate, as far as they are known. */
export const about = ({ kind, bitrate }: Pick<Station, 'kind' | 'bitrate'>) =>
  [KINDS[kind], bitrate === null ? '' : `${bitrate} kbps`].filter(Boolean).join(', ')
