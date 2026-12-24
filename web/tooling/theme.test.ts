// @vitest-environment node
// The light colors and the base styles. src/contrast.test.ts checks both themes.
import { readFileSync } from 'node:fs'
import { expect, test } from 'vitest'

const css = readFileSync(new URL('../src/theme.css', import.meta.url), 'utf8')
const light = css.slice(css.indexOf('\n:root {'), css.indexOf('\n}', css.indexOf('\n:root {')))
const tokens = new Map(
  [...light.matchAll(/--([a-z-]+):\s*(#[0-9a-f]{6});/g)].map((match) => [match[1]!, match[2]!]),
)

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

test('honors reduced motion, shows focus, and uses Verdana', () => {
  expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\)/)
  expect(css).toMatch(/:focus-visible\s*\{[^}]*outline:/)
  expect(css).toMatch(/Verdana,\s*'DejaVu Sans'/)
})
