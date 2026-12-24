// Covers by track are cached for five minutes. A version in the URL, which changes with
// every new choice on this device, shows the new one at once, also after a reload.
import { persistedSignal } from '../storage'

export const coverVersion = persistedSignal<number>('fig.coverVersion', 0, (value) =>
  typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : undefined,
)

/** A cover changed. Every image of a cover by track asks again. */
export function coversChanged(): void {
  coverVersion.value = Math.max(Date.now(), coverVersion.value + 1)
}

/** Reading it in a component or an effect makes that follow the version. */
export function coverUrl(trackId: number, size: 64 | 300 | 1000): string {
  const version = coverVersion.value
  return `/api/covers/${trackId}?size=${size}${version ? `&v=${version}` : ''}`
}
