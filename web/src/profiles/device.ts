import { signal } from '@preact/signals'
import { profileId } from '../api/client'
import { deviceSettings, nowPlaying } from '../player/commands'
import { inUse } from '../player/inUse'
import { persistedSignal } from '../storage'

// What the gate remembers about this device, and why it may be asking.

const BREAK_SECONDS = 30 * 60

export const DEVICE_KINDS = [
  { shared: false, label: 'Just me: fig remembers you on this device' },
  { shared: true, label: 'Shared: fig asks who is listening after a break' },
]

/** Whether "Just me or Shared" has been answered here. */
export const kindAsked = persistedSignal('fig.deviceKindAsked', false, (value) =>
  typeof value === 'boolean' ? value : undefined,
)

/** When someone last said who they are, in Unix seconds. */
export const lastChosenAt = persistedSignal<number | null>('fig.profileChosenAt', null, (value) =>
  typeof value === 'number' ? value : undefined,
)

/** Someone asked to switch profiles. */
export const switching = signal(false)

/** A shared device came back after a break. */
export const afterBreak = signal(false)

export const nowSeconds = () => Math.floor(Date.now() / 1000)

export function setShared(shared: boolean): void {
  // Saying so is as good as a choice: the break starts now, not in the past.
  lastChosenAt.value = nowSeconds()
  kindAsked.value = true
  deviceSettings.value = { ...deviceSettings.value, shared }
}

/** While it is heard, radio moves the start of the break on, as a song does. */
export function noteRadioListening(): void {
  if (inUse.peek()?.radio.shown.peek()?.status !== 'playing') return
  const seconds = nowSeconds()
  // Once a minute is close enough, and spares the storage of the browser.
  if (seconds - (deviceSettings.peek().lastPlayedAt ?? 0) < 60) return
  deviceSettings.value = { ...deviceSettings.peek(), lastPlayedAt: seconds }
}

export function breakIsOver(): boolean {
  const { shared, lastPlayedAt } = deviceSettings.peek()
  if (!shared || !kindAsked.peek() || profileId.peek() === null) return false
  if (nowPlaying.peek()?.playing || inUse.peek()?.radio.playing.peek()) return false
  return nowSeconds() - Math.max(lastPlayedAt ?? 0, lastChosenAt.peek() ?? 0) >= BREAK_SECONDS
}
