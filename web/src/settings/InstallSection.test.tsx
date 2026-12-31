import { act, fireEvent, render, screen } from '@testing-library/preact'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { settle } from '../profiles/testServer'
import { installPrompt, installWay, justInstalled, listenForInstall, type InstallFacts } from './install'
import { InstallSection } from './InstallSection'

const ANDROID = 'Mozilla/5.0 (Linux; Android 10; K) Chrome/159.0.0.0 Mobile Safari/537.36'
const IPAD = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/26.0 Safari/605.1.15'
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) Mobile/15E148 Safari/604.1'

const facts = (more: Partial<InstallFacts> = {}): InstallFacts => ({
  offered: false,
  installed: false,
  standalone: false,
  secure: true,
  userAgent: ANDROID,
  maxTouchPoints: 5,
  ...more,
})

const page = new EventTarget()
listenForInstall(page)

function offer(prompt = vi.fn(() => Promise.resolve())) {
  const event = Object.assign(new Event('beforeinstallprompt', { cancelable: true }), { prompt })
  void act(() => void page.dispatchEvent(event))
  return { event, prompt }
}

async function press() {
  fireEvent.click(screen.getByRole('button', { name: 'Install' }))
  await settle()
}

beforeEach(() => {
  installPrompt.value = null
  justInstalled.value = false
})
afterEach(() => void vi.unstubAllGlobals())

test.each([
  ['the browser offers it', { offered: true }, 'button'],
  ['nothing is offered on an https address', {}, 'menu'],
  ['the address is plain http', { secure: false }, 'https'],
  ['an iPhone', { userAgent: IPHONE }, 'share'],
  ['an iPad, which calls itself a Mac', { userAgent: IPAD }, 'share'],
  ['an iPhone at home, over http', { userAgent: IPHONE, secure: false }, 'share'],
  ['a real Mac', { userAgent: IPAD, maxTouchPoints: 0 }, 'menu'],
  ['just installed', { installed: true }, 'installed'],
  ['in the installed app', { standalone: true, offered: true }, 'open'],
] as const)('the way to install: %s', (_name, more, way) => {
  expect(installWay(facts(more))).toBe(way)
})

test("the button shows the browser's own question, once, and Chrome's bar stays away", async () => {
  render(<InstallSection />)
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
  const { event, prompt } = offer()
  expect(event.defaultPrevented).toBe(true)
  await press()
  expect(prompt).toHaveBeenCalledTimes(1)
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
})

test('a second offer, as after No, brings the button back', async () => {
  render(<InstallSection />)
  offer()
  await press()
  offer()
  expect(screen.getByRole('button', { name: 'Install' })).toBeInTheDocument()
})

test('a browser that refuses the question leaves the way through its menu', async () => {
  vi.stubGlobal('isSecureContext', true)
  render(<InstallSection />)
  offer(vi.fn(() => Promise.reject(new Error('no'))))
  await press()
  expect(screen.getByText(/menu of your browser/)).toBeInTheDocument()
})

test('says so once it is installed', () => {
  render(<InstallSection />)
  offer()
  void act(() => void page.dispatchEvent(new Event('appinstalled')))
  expect(screen.getByRole('status')).toHaveTextContent('fig is installed.')
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
})

test('is not shown in the installed app', () => {
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: query === '(display-mode: standalone)' }))
  offer()
  const { container } = render(<InstallSection />)
  expect(container).toBeEmptyDOMElement()
})
