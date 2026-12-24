import { act, fireEvent, render, screen, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { loginNeeded, profileId } from '../api/client'
import { App } from '../App'
import { kindAsked } from '../profiles/device'
import { layoutKind, showPane, visiblePane } from './panes'
import { sidebarWidth } from './Wide'

function at(width: number) {
  void act(() => {
    window.innerWidth = width
    window.dispatchEvent(new Event('resize'))
  })
}

beforeEach(() => {
  window.innerWidth = 1280
  visiblePane.value = 'context'
  sidebarWidth.value = 370
  loginNeeded.value = false
  // Someone is already listening, so the profile gate has nothing to ask.
  profileId.value = 1
  kindAsked.value = true
})
afterEach(() => vi.unstubAllGlobals())

const sidebar = () => screen.getByTestId('sidebar')
const splitter = () => screen.queryByRole('separator', { name: 'Sidebar width' })

test('1000 px and wider: a tab strip, a 370 px sidebar that drags, and the playlist', () => {
  render(<App />)
  at(1000)
  expect(layoutKind.value).toBe('wide')
  expect(screen.getByRole('tablist', { name: 'Sidebar' })).toHaveAttribute(
    'aria-orientation',
    'vertical',
  )
  expect(sidebar()).toHaveStyle({ width: '370px' })
  expect(splitter()).toHaveAttribute('aria-valuenow', '370')
  expect(screen.getByRole('region', { name: 'Playlist' })).toBeInTheDocument()
  expect(screen.queryByRole('tablist', { name: 'Panes' })).not.toBeInTheDocument()
})

test('600 to 999 px: a 300 px sidebar and no drag', () => {
  render(<App />)
  for (const width of [999, 600]) {
    at(width)
    expect(layoutKind.value).toBe('medium')
    expect(sidebar()).toHaveStyle({ width: '300px' })
    expect(splitter()).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Playlist' })).toBeInTheDocument()
  }
})

test('below 600 px: one pane, chosen in a bottom bar', async () => {
  const user = userEvent.setup()
  render(<App />)
  at(599)
  expect(layoutKind.value).toBe('phone')
  const bar = screen.getByRole('tablist', { name: 'Panes' })
  expect(within(bar).getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
    'Context',
    'Collection',
    'Playlist',
  ])
  expect(screen.queryByRole('region', { name: 'Playlist' })).not.toBeInTheDocument()
  await user.click(within(bar).getByRole('tab', { name: 'Playlist' }))
  expect(screen.getByRole('region', { name: 'Playlist' })).toBeVisible()
  await user.click(within(bar).getByRole('tab', { name: 'Context' }))
  expect(screen.getByRole('region', { name: 'Playlist', hidden: true })).not.toBeVisible()
})

test('on the phone, saved playlists are a pane that belongs to Collection', () => {
  render(<App />)
  at(400)
  void act(() => showPane('playlists'))
  const bar = screen.getByRole('tablist', { name: 'Panes' })
  expect(within(bar).getByRole('tab', { name: 'Collection' })).toHaveAttribute(
    'aria-selected',
    'true',
  )
  expect(screen.getByRole('heading', { name: 'Playlists' })).toBeInTheDocument()
  fireEvent.click(within(bar).getByRole('tab', { name: 'Collection' }))
  expect(visiblePane.value).toBe('collection')
})

test('a pane with no tab yet, such as the phone playlist, leaves the wide sidebar on Context', () => {
  visiblePane.value = 'playlist'
  render(<App />)
  expect(screen.getByRole('tab', { name: 'Context' })).toHaveAttribute('aria-selected', 'true')
})

test('the sidebar edge can be dragged from 280 to 560 px', () => {
  render(<App />)
  const edge = splitter()!
  fireEvent.pointerDown(edge, { clientX: 416, pointerId: 1, button: 0 })
  fireEvent.pointerMove(edge, { clientX: 466, pointerId: 1 })
  expect(sidebar()).toHaveStyle({ width: '420px' })
  fireEvent.pointerMove(edge, { clientX: 2000, pointerId: 1 })
  expect(sidebar()).toHaveStyle({ width: '560px' })
  fireEvent.pointerMove(edge, { clientX: 0, pointerId: 1 })
  expect(sidebar()).toHaveStyle({ width: '280px' })
  fireEvent.pointerUp(edge, { clientX: 0, pointerId: 1 })
  fireEvent.pointerMove(edge, { clientX: 500, pointerId: 1 })
  expect(sidebar()).toHaveStyle({ width: '280px' })
})

test('the sidebar edge moves with the keyboard, and the width is kept', async () => {
  const user = userEvent.setup()
  render(<App />)
  splitter()!.focus()
  await user.keyboard('{ArrowRight}')
  expect(sidebar()).toHaveStyle({ width: '380px' })
  await user.keyboard('{End}')
  expect(splitter()).toHaveAttribute('aria-valuenow', '560')
  await user.keyboard('{Home}')
  expect(splitter()).toHaveAttribute('aria-valuenow', '280')
  expect(localStorage.getItem('fig.sidebarWidth')).toBe('280')
})

test('a needed login shows a banner with a way to sign in, and a check on return', () => {
  const fetchMock = vi.fn<typeof fetch>(() =>
    Promise.resolve(new Response('{}', { headers: { 'Content-Type': 'application/json' } })),
  )
  vi.stubGlobal('fetch', fetchMock)
  render(<App />)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  void act(() => void (loginNeeded.value = true))
  expect(screen.getByRole('alert')).toHaveTextContent('sign in again')
  const link = screen.getByRole('link', { name: 'Sign in' })
  // A new tab, so that what is playing carries on in this one.
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('href', '/')
  fireEvent(document, new Event('visibilitychange'))
  expect(fetchMock).toHaveBeenCalledWith('/api/health', expect.anything())
})
