// @vitest-environment node
import { expect, test } from 'vitest'
import config from '../vite.config'

test('builds the playback lab as a second page', () => {
  const input = Object.values(config.build?.rolldownOptions?.input ?? {})
  expect(input.some((path) => path.endsWith('/web/index.html'))).toBe(true)
  expect(input.some((path) => path.endsWith('/web/lab/playback.html'))).toBe(true)
})
