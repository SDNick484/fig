import type { Timers } from '../listening/outbox'

export interface Waiting {
  /** Resolves after `ms`, or as soon as hurry() is called. */
  wait: (ms: number) => Promise<void>
  /** The network or the login is back, so nothing that waits to try again has to wait longer. */
  hurry: () => void
}

export function createWaiting(timers: Timers): Waiting {
  const waiting = new Set<() => void>()
  return {
    wait: (ms) =>
      new Promise((resolve) => {
        const done = () => {
          timers.clear(timer)
          waiting.delete(done)
          resolve()
        }
        const timer = timers.set(done, ms)
        waiting.add(done)
      }),
    hurry() {
      for (const done of [...waiting]) done()
    },
  }
}
