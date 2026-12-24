// What the tests of the Lyrics and Wiki tabs share.
import { act } from '@testing-library/preact'
import { vi } from 'vitest'

export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

/** Stubs fetch with one function from the path to the answer. */
export function serve(answer: (path: string) => unknown) {
  const fetch = vi.fn<(path: string) => Promise<Response>>(async (path) => {
    const body = await answer(path)
    return body instanceof Response ? body : json(body)
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

/** Lets fake time pass, with the effects and answers that come in it. */
export const pass = (ms = 0) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })

export function later<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => (resolve = done))
  return { promise, resolve }
}

export function setPageVisibility(state: 'visible' | 'hidden'): void {
  Object.defineProperty(document, 'visibilityState', { configurable: true, value: state })
  void act(() => void document.dispatchEvent(new Event('visibilitychange')))
}
