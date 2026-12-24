import { act, render, screen } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { useState } from 'preact/hooks'
import { beforeEach, expect, test, vi } from 'vitest'
import { nowPlaying } from '../player/commands'
import { sidebarTabs } from '../sidebar/registry'
import { ContextPane, contextSubtab } from './ContextPane'

const mounted = vi.fn<() => void>()

function Music() {
  useState(() => mounted())
  return <p>track {nowPlaying.value?.trackId ?? 'none'}</p>
}

vi.mock('./registry', () => ({
  contextTabs: () => [
    { id: 'music', label: 'Music', order: 10, component: () => <Music /> },
    { id: 'lyrics', label: 'Lyrics', order: 20, component: () => <p>words</p> },
  ],
}))

beforeEach(() => {
  contextSubtab.value = null
  nowPlaying.value = null
  mounted.mockClear()
})

test('is the first sidebar tab', () => {
  expect(sidebarTabs()[0]).toMatchObject({ id: 'context', label: 'Context', order: 10 })
})

test('shows the context tabs as its own tabs, the first one chosen', () => {
  render(<ContextPane />)
  expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual(['Music', 'Lyrics'])
  expect(screen.getByRole('tabpanel')).toHaveTextContent('track none')
})

test('stays on the chosen tab, without mounting it again, when the song changes', () => {
  render(<ContextPane />)
  void act(() => void (nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }))
  void act(() => void (nowPlaying.value = { trackId: 2, positionMs: 0, playing: true }))
  expect(screen.getByRole('tabpanel')).toHaveTextContent('track 2')
  expect(mounted).toHaveBeenCalledOnce()
})

test('remembers the chosen tab when the pane is opened again', async () => {
  const view = render(<ContextPane />)
  await userEvent.setup().click(screen.getByRole('tab', { name: 'Lyrics' }))
  view.unmount()
  render(<ContextPane />)
  expect(screen.getByRole('tab', { name: 'Lyrics' })).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('tabpanel')).toHaveTextContent('words')
})
