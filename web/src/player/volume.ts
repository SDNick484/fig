import { persistedSignal } from '../storage'

/** From 0 to 1, for this device. */
export const volume = persistedSignal('fig.volume', 1, (value) =>
  typeof value === 'number' && value >= 0 && value <= 1 ? value : undefined,
)

/** iOS leaves the volume to the buttons on the device, and ignores what a page sets. */
export function canSetVolume(audio: { volume: number } = document.createElement('audio')): boolean {
  audio.volume = 0.5
  return audio.volume === 0.5
}
