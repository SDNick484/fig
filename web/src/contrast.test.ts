/// <reference types="node" />
// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { expect, test } from 'vitest'

const read = (path: string) => readFileSync(join(process.cwd(), path), 'utf8')
const css = read('src/theme.css')

function tokens(selector: string): Map<string, string> {
  const start = css.indexOf(`\n${selector} {`)
  const block = css.slice(start, css.indexOf('\n}', start))
  return new Map(
    [...block.matchAll(/--([a-z-]+):\s*([^;]+);/g)].map((match) => [match[1]!, match[2]!]),
  )
}

const light = tokens(':root')
const dark = tokens(":root[data-theme='dark']")
const themes = [
  ['light', light],
  ['dark', dark],
] as const

function contrast(of: Map<string, string>, one: string, other: string): number {
  const luminance = (name: string) => {
    const hex = of.get(name)
    if (!/^#[0-9a-f]{6}$/.test(hex ?? '')) throw new Error(`no solid color --${name}`)
    const [r, g, b] = [1, 3, 5].map((at) => {
      const value = parseInt(hex!.slice(at, at + 2), 16) / 255
      return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
    })
    return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!
  }
  const [high, low] = [luminance(one), luminance(other)].sort((a, b) => b - a)
  return (high! + 0.05) / (low! + 0.05)
}

test('has the dark colors of the design', () => {
  expect(Object.fromEntries(dark)).toMatchObject({
    ink: '#e6ecf6',
    'ink-soft': '#a5b3ca',
    paper: '#131b2a',
    stripe: '#192336',
    context: '#1d2940',
    chrome: '#0d1420',
    line: '#32425f',
    bar: '#34598c',
    'bar-deep': '#294871',
    fig: '#a83a72',
    star: '#f0b93a',
    'star-edge': '#f0b93a',
    focus: '#ffb86b',
    warn: '#f2b632',
  })
})

test.each([
  ['on-bar', '#ffffff', '#ffffff'],
  ['fig-text', '#8a2a5b', '#f08fbd'],
  ['link', '#2f5486', '#9cc0f0'],
  ['on-warn', '#1b2840', '#1b2840'],
])('--%s is %s in light and %s in dark', (name, inLight, inDark) => {
  expect([light.get(name), dark.get(name)]).toEqual([inLight, inDark])
})

test('both themes have the same colors', () => {
  expect([...dark.keys()].sort()).toEqual([...light.keys()].filter((n) => n !== 'touch').sort())
})

// Every pair of text and background the styles use. AA asks 4.5 to 1 for text.
const TEXT: [string, string][] = [
  ['ink', 'paper'],
  ['ink', 'stripe'],
  ['ink', 'context'],
  ['ink', 'chrome'],
  ['ink-soft', 'paper'],
  ['ink-soft', 'stripe'],
  ['ink-soft', 'context'],
  ['on-bar', 'bar'],
  ['on-bar', 'bar-deep'],
  ['on-bar', 'fig'],
  ['on-warn', 'warn'],
  ['paper', 'ink'], // the message at the bottom, and the time over the moodbar
  ['fig-text', 'paper'],
  ['fig-text', 'context'],
  ['link', 'paper'],
  ['link', 'context'],
]

// Shapes that carry meaning, and the focus outline, ask 3 to 1.
const SHAPES: [string, string][] = [
  ['star-edge', 'paper'],
  ['star-edge', 'stripe'],
  ['star-edge', 'context'],
  ['focus', 'paper'],
  ['focus', 'stripe'],
  ['focus', 'context'],
  ['focus', 'chrome'],
  ['on-bar', 'fig'],
  ['on-bar', 'bar'],
  ['link', 'line'], // a meter's fill and its track
  ['mark', 'paper'],
  ['mark', 'stripe'],
]

test.each(themes)('%s: text meets AA', (_theme, of) => {
  for (const [text, background] of TEXT) {
    expect(contrast(of, text, background), `${text} on ${background}`).toBeGreaterThanOrEqual(4.5)
  }
})

test.each(themes)('%s: shapes can be told apart', (_theme, of) => {
  for (const [shape, background] of SHAPES) {
    expect(contrast(of, shape, background), `${shape} on ${background}`).toBeGreaterThanOrEqual(3)
  }
})

test('text and meters on a color use the tokens for it', () => {
  const styles = files('src').filter((path) => path.endsWith('.css'))
  for (const path of styles) {
    expect(read(path), path).not.toMatch(/(?<![-\w])color:\s*var\(--(fig|bar|bar-deep)\)/)
  }
  expect(read('src/context/music/MusicTab.css')).toMatch(
    /\.fig-music-meter > span \{[^}]*background: var\(--link\)/,
  )
})

test('the moodbar thumbnail has an edge', () => {
  expect(read('src/moodbar/moodbar.css')).toMatch(
    /\.fig-moodbar-thumb \{[^}]*outline: 1px solid var\(--mood-edge\)/,
  )
})

function files(folder: string): string[] {
  return readdirSync(join(process.cwd(), folder), { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => relative(process.cwd(), join(entry.parentPath, entry.name)))
}

// theme.css holds the colors. Profile colors and the moodbar styles are exceptions, and so are the
// icon and the manifest, which the system reads without the page's styles.
const ALLOWED = [
  'src/theme.css',
  'src/profiles/colors.ts',
  'src/settings/MoodbarPreview.tsx',
  'public/icon.svg',
  'public/manifest.webmanifest',
]
const COLOR =
  /#(?:[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})\b|\b(?:rgba?|hsla?|hwb|oklch|oklab)\(|(?:color|background|border|outline|shadow|fill|stroke)[\w-]*(?<!:):(?!:)[^;{}]*\b(?:white|black|red|green|blue|gr[ae]y|yellow|orange|purple)\b/i

test('a color value is written nowhere else', () => {
  const checked = ['index.html', ...files('public'), ...files('src')].filter(
    // Tests and their helpers make up colors to work with.
    (path) =>
      !ALLOWED.includes(path) &&
      !path.endsWith('.png') && // Not text: its bytes can look like anything.
      !/(\.test\.tsx?|\/test[A-Z]\w*\.tsx?)$/.test(path),
  )
  expect(checked).toContain('src/player/PlayerBar.css')
  for (const path of checked) {
    const found = read(path)
      .split('\n')
      .filter((line) => COLOR.test(line))
    expect(found, path).toEqual([])
  }
})
