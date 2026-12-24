import { effect, signal, type Signal } from '@preact/signals'

// Browser storage can be missing, full, or forbidden (private modes), and what it
// holds can be damaged. None of that may stop the app: it only forgets.

/** `parse` returns undefined for a value it does not accept. */
export function readStored<T>(key: string, parse: (value: unknown) => T | undefined, fallback: T): T {
  try {
    const text = window.localStorage.getItem(key)
    if (text === null) return fallback
    return parse(JSON.parse(text)) ?? fallback
  } catch {
    return fallback
  }
}

export function writeStored(key: string, value: unknown): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(value))
  } catch {
    // Kept for this visit only.
  }
}

/** A signal that is read from browser storage once and written back on every change. */
export function persistedSignal<T>(
  key: string,
  fallback: T,
  parse: (value: unknown) => T | undefined,
): Signal<T> {
  const state = signal(readStored(key, parse, fallback))
  effect(() => writeStored(key, state.value))
  return state
}
