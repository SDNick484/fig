// @vitest-environment node
import { readFileSync } from 'node:fs'
import { expect, test } from 'vitest'

const css = readFileSync(new URL('../src/theme.css', import.meta.url), 'utf8')
const tokens = new Map(
  [...css.matchAll(/--([a-z-]+):\s*(#[0-9a-f]{6});/g)].map((match) => [match[1]!, match[2]!]),
)

function luminance(name: string): number {
  const hex = tokens.get(name)
  if (hex === undefined) throw new Error(`no token --${name}`)
  const [r, g, b] = [1, 3, 5].map((at) => {
    const value = parseInt(hex.slice(at, at + 2), 16) / 255
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!
}

function contrast(one: string, other: string): number {
  const [light, dark] = [luminance(one), luminance(other)].sort((a, b) => b - a)
  return (light! + 0.05) / (dark! + 0.05)
}

test('has the color tokens of spec 4.4', () => {
  expect(Object.fromEntries(tokens)).toMatchObject({
    ink: '#1b2840',
    paper: '#ffffff',
    stripe: '#eef3fa',
    context: '#d9e5f4',
    bar: '#4470a8',
    fig: '#8a2a5b',
    star: '#d99a00',
  })
})

// Every pair of text and background the styles use. AA asks 4.5 to 1 for text.
test.each([
  ['ink', 'paper'],
  ['ink', 'stripe'],
  ['ink', 'context'],
  ['ink', 'chrome'],
  ['ink', 'warn'],
  ['ink-soft', 'paper'],
  ['ink-soft', 'stripe'],
  ['ink-soft', 'context'],
  ['paper', 'bar'],
  ['paper', 'bar-deep'],
  ['paper', 'fig'],
  ['paper', 'ink'],
  ['fig', 'paper'],
  ['bar-deep', 'paper'],
  ['bar-deep', 'context'],
])('text in %s on %s meets AA', (text, background) => {
  expect(contrast(text, background)).toBeGreaterThanOrEqual(4.5)
})

// Shapes that carry meaning, and the focus outline, ask 3 to 1.
test.each([
  ['star-edge', 'paper'],
  ['star-edge', 'stripe'],
  ['star-edge', 'context'],
  ['focus', 'paper'],
  ['focus', 'stripe'],
  ['focus', 'context'],
  ['focus', 'chrome'],
  ['paper', 'fig'],
  ['paper', 'bar'],
])('%s against %s can be told apart', (shape, background) => {
  expect(contrast(shape, background)).toBeGreaterThanOrEqual(3)
})

test('honors reduced motion, shows focus, and uses Verdana', () => {
  expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\)/)
  expect(css).toMatch(/:focus-visible\s*\{[^}]*outline:/)
  expect(css).toMatch(/Verdana,\s*'DejaVu Sans'/)
})
