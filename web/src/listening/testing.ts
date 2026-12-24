// Fakes for the tests of this folder.
import type { Page, Store, Timers } from './outbox'

/** The global timers, looked up on each call so that Vitest's fake ones are used. */
export const timers: Timers = {
  set: (run, ms) => setTimeout(run, ms),
  clear: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
}

export function fakeStore() {
  const items = new Map<string, string>()
  const store = {
    broken: null as 'getItem' | 'setItem' | 'both' | null,
    getItem(key: string): string | null {
      if (store.broken === 'getItem' || store.broken === 'both') throw new Error('private mode')
      return items.get(key) ?? null
    },
    setItem(key: string, value: string): void {
      if (store.broken === 'setItem' || store.broken === 'both') throw new Error('quota')
      items.set(key, value)
    },
    removeItem(key: string): void {
      items.delete(key)
    },
  }
  return store satisfies Store
}

export function fakePage() {
  const window = new EventTarget()
  const document = Object.assign(new EventTarget(), { visibilityState: 'visible' })
  return {
    window,
    document,
    setVisibility(state: 'visible' | 'hidden'): void {
      document.visibilityState = state
      document.dispatchEvent(new Event('visibilitychange'))
    },
  } satisfies Page & { setVisibility(state: 'visible' | 'hidden'): void }
}
