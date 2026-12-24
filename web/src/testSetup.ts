import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/preact'
import { afterEach } from 'vitest'
import { TestResizeObserver } from './testResizeObserver'

globalThis.ResizeObserver ??= TestResizeObserver

afterEach(() => {
  cleanup()
  globalThis.localStorage?.clear()
})
