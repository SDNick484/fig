// The layouts with all three sidebar tabs in place, as they will be.
import { act, render, screen } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, test, vi } from 'vitest'
import { App } from '../App'
import { showPane, visiblePane } from './panes'

vi.mock('../sidebar/registry', () => {
  // Made once: a component must be the same one from render to render.
  const tabs = ['context', 'collection', 'playlists'].map((id, index) => ({
    id,
    label: id[0]!.toUpperCase() + id.slice(1),
    order: index,
    component: () => <input aria-label={`${id} field`} />,
  }))
  return { sidebarTabs: () => tabs }
})

beforeEach(() => {
  window.innerWidth = 1280
  visiblePane.value = 'context'
})

test('wide: the vertical tabs work with the arrow keys and keep what a pane holds', async () => {
  const user = userEvent.setup()
  render(<App />)
  await user.click(screen.getByRole('tab', { name: 'Context' }))
  await user.keyboard('{ArrowDown}')
  expect(screen.getByRole('tab', { name: 'Collection' })).toHaveFocus()
  await user.type(screen.getByLabelText('collection field'), 'kept')
  void act(() => showPane('playlists'))
  expect(screen.getByRole('tab', { name: 'Playlists' })).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByLabelText('collection field')).not.toBeVisible()
  await user.click(screen.getByRole('tab', { name: 'Collection' }))
  expect(screen.getByLabelText('collection field')).toHaveValue('kept')
})

test('phone: the playlists open over the collection, and both keep what they hold', async () => {
  const user = userEvent.setup()
  window.innerWidth = 390
  render(<App />)
  await user.click(screen.getByRole('tab', { name: 'Collection' }))
  await user.type(screen.getByLabelText('collection field'), 'tree')
  void act(() => showPane('playlists'))
  await user.type(screen.getByLabelText('playlists field'), 'list')
  expect(screen.getByLabelText('collection field')).not.toBeVisible()
  await user.click(screen.getByRole('tab', { name: 'Collection' }))
  expect(screen.getByLabelText('collection field')).toHaveValue('tree')
  expect(screen.getByLabelText('playlists field')).not.toBeVisible()
  void act(() => showPane('playlists'))
  expect(screen.getByLabelText('playlists field')).toHaveValue('list')
})
