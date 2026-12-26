import { ApiError } from '../api/client'
import type { Timers } from '../listening/outbox'

/** Fails like a request with no network if there is no answer in time. In a dead spot none may come. */
export async function inTime<T>(timers: Timers, answer: Promise<T>, ms: number): Promise<T> {
  let timer: unknown
  const late = new Promise<never>((_, reject) => {
    timer = timers.set(() => reject(new ApiError('network', 0, 'The server cannot be reached')), ms)
  })
  try {
    return await Promise.race([answer, late])
  } finally {
    timers.clear(timer)
  }
}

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
