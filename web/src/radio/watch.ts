// Asks for the stations when the app starts: the Radio tab is there only once they have arrived.
import { effect } from '@preact/signals'
import { showPane, visiblePane } from '../layout/panes'
import { radioOff, reloadStations, stations } from './stations'

const WAITS_MS = [5000, 15_000, 60_000]

/**
 * For the layouts. It asks until there is an answer, and leaves the Radio pane when the server
 * stops allowing radio. Returns what stops it.
 */
export function watchStations(): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined
  let tries = 0
  let stopped = false

  const ask = () => {
    clearTimeout(timer)
    if (stopped || stations.peek()) return
    reloadStations().catch(() => {
      if (stopped) return
      clearTimeout(timer)
      timer = setTimeout(ask, WAITS_MS[Math.min(tries++, WAITS_MS.length - 1)])
    })
  }
  ask()
  window.addEventListener('online', ask)
  const stopLeaving = effect(() => {
    if (radioOff.value && visiblePane.value === 'radio') showPane('collection')
  })

  return () => {
    stopped = true
    clearTimeout(timer)
    window.removeEventListener('online', ask)
    stopLeaving()
  }
}
