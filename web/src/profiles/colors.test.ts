import { expect, test } from 'vitest'
import { SWATCHES } from './colors'

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((at) => {
    const value = parseInt(hex.slice(at, at + 2), 16) / 255
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!
}

test('there are eight different colors', () => {
  expect(new Set(SWATCHES.map((swatch) => swatch.color)).size).toBe(8)
})

test.each(SWATCHES)('white text on $name meets AA', ({ color }) => {
  expect(color).toMatch(/^#[0-9a-f]{6}$/)
  expect(1.05 / (luminance(color) + 0.05)).toBeGreaterThanOrEqual(4.5)
})
