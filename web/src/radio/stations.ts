// The stations of the house, in order. The Radio tab shows them, and Previous and Next go through them.
import { batch, signal, type ReadonlySignal } from '@preact/signals'
import { api, ApiError } from '../api/client'
import type { Station } from '../api/types'

const list = signal<Station[] | null>(null)
const off = signal(false)

/** Null until they were loaded once. */
export const stations: ReadonlySignal<Station[] | null> = list
/** The server allows no radio, because it may not contact anyone outside the house. */
export const radioOff: ReadonlySignal<boolean> = off

let latest = 0

/** Asks for the list again. Fails with an ApiError, and the list from before is still there. */
export async function reloadStations(): Promise<void> {
  const mine = ++latest
  try {
    const answer = await api<{ stations: Station[] }>('/api/radio/stations')
    if (mine !== latest) return
    batch(() => {
      list.value = answer.stations
      off.value = false
    })
  } catch (error) {
    if (mine !== latest) return
    if (!(error instanceof ApiError && error.code === 'radio_off')) throw error
    batch(() => {
      list.value = null
      off.value = true
    })
  }
}

/** Shows a change at once, ahead of the list that the server sends next. */
export function changeStations(to: (stations: Station[]) => Station[]): void {
  const before = list.peek()
  if (!before) return
  // A list already on its way is from before this change.
  latest++
  list.value = to(before)
}
