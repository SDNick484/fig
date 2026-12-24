/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

const source = readFileSync(resolve(process.cwd(), 'public/theme.js'), 'utf8')
const root = document.documentElement

let listeners: [EventTarget, string, EventListenerOrEventListenerObject][] = []
const device = { matches: false, change: () => {} }

function run(): void {
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  const script = new Function(source) as () => void
  script()
}

const store = (value: unknown) => localStorage.setItem('fig.deviceSettings', JSON.stringify(value))
const choose = (detail: string) =>
  window.dispatchEvent(new CustomEvent('fig-theme', { detail }))

beforeEach(() => {
  listeners = []
  for (const target of [window, document]) {
    const add = target.addEventListener.bind(target)
    vi.spyOn(target, 'addEventListener').mockImplementation((type, listener) => {
      listeners.push([target, type, listener])
      add(type, listener)
    })
  }
  device.matches = false
  vi.stubGlobal('matchMedia', () => ({
    get matches() {
      return device.matches
    },
    addEventListener: (_type: string, listener: () => void) => (device.change = listener),
  }))
  localStorage.clear()
  root.removeAttribute('data-theme')
  root.removeAttribute('style')
  const meta = document.createElement('meta')
  meta.name = 'theme-color'
  document.head.replaceChildren(meta)
})

afterEach(() => {
  for (const [target, type, listener] of listeners) target.removeEventListener(type, listener)
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

test.each([
  [false, undefined, 'light'],
  [true, undefined, 'dark'],
  [true, 'auto', 'dark'],
  [true, 'light', 'light'],
  [false, 'dark', 'dark'],
  [true, 'purple', 'dark'],
])('a device in dark mode %s with the choice %s is %s', (dark, theme, expected) => {
  device.matches = dark
  store({ quality: 'auto', theme })
  run()
  expect(root.getAttribute('data-theme')).toBe(expected)
  expect(root.style.colorScheme).toBe(expected)
})

test('automatic follows the device while the page is open, and a choice does not', () => {
  run()
  device.matches = true
  device.change()
  expect(root.getAttribute('data-theme')).toBe('dark')
  choose('light')
  expect(root.getAttribute('data-theme')).toBe('light')
  device.change()
  expect(root.getAttribute('data-theme')).toBe('light')
  choose('auto')
  expect(root.getAttribute('data-theme')).toBe('dark')
})

test('the theme-color meta tag takes the header color once the styles are in', () => {
  run()
  const meta = document.querySelector('meta[name="theme-color"]')!
  expect(meta.getAttribute('content')).toBeNull()
  root.style.setProperty('--chrome', 'teal')
  window.dispatchEvent(new Event('load'))
  expect(meta.getAttribute('content')).toBe('teal')
})

test.each([
  ['damaged storage', () => localStorage.setItem('fig.deviceSettings', '{')],
  ['a stored null', () => store(null)],
  [
    'forbidden storage',
    () =>
      vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
        throw new Error('forbidden')
      }),
  ],
  ['no matchMedia', () => vi.stubGlobal('matchMedia', undefined)],
])('does not throw with %s', (_name, break_) => {
  break_()
  expect(run).not.toThrow()
  expect(root.getAttribute('data-theme')).toBe('light')
})

test('is old JavaScript, loaded before the app as a plain script', () => {
  const code = source.replace(/\/\/.*$/gm, '')
  expect(code).not.toMatch(/=>|`|\b(const|let|class|async|await)\b|\?\.|\?\?/)
  const page = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8')
  const head = page.slice(0, page.indexOf('</head>'))
  expect(head).toContain('<script src="/theme.js"></script>')
})
