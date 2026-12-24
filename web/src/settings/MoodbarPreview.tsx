import type { ProfileSettings } from '../api/types'

export type MoodbarStyle = ProfileSettings['moodbarStyle']

// A rough idea of each style, until the real renderer draws this preview.
const LOOKS: Record<MoodbarStyle, string> = {
  normal: 'linear-gradient(90deg, #6b2f8f, #2f6fb3, #3f9d5a, #c9a227, #b3472f)',
  angry: 'linear-gradient(90deg, #5a0f0f, #b3261e, #e0621b, #8a1c1c, #e8a33a)',
  frozen: 'linear-gradient(90deg, #17365c, #2f7fb8, #8fd0e0, #4a63b0, #b9e4ef)',
  happy: 'linear-gradient(90deg, #e0487a, #f2a531, #f4e04d, #5cc46a, #43b7d9)',
  system: 'linear-gradient(90deg, #2f5486, #4470a8, #9db4d4, #4470a8, #2f5486)',
}

export function MoodbarPreview({ style }: { style: MoodbarStyle }) {
  return <span class="fig-settings-mood" aria-hidden="true" style={{ backgroundImage: LOOKS[style] }} />
}
