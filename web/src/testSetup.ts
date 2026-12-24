import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/preact'
import { afterAll, afterEach } from 'vitest'
import { TestResizeObserver } from './testResizeObserver'

globalThis.ResizeObserver ??= TestResizeObserver

afterEach(() => {
  cleanup()
  globalThis.localStorage?.clear()
})

// Preact runs an effect up to 35 ms after the drawing that asked for it. If the page of a test
// file is gone by then, that is an error that fails the whole run, so the page waits for it.
// Taken here, because a test may have put a false clock in its place.
const later = globalThis.setTimeout
const pause = (ms: number) => new Promise((resolve) => later(resolve, ms))
afterAll(async () => {
  await pause(40)
  await pause(5) // The effects themselves run one turn later.
})
