import { fireEvent, render, screen } from '@testing-library/preact'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import { App } from '../App'
import { settingsOpen } from '../layout/panes'
import { deviceSettings } from '../player/commands'
import { kindAsked } from './device'
import { profile, reset, server, settle } from './testServer'

const alex = profile(1, 'Alex')
const sam = profile(2, 'Sam')

beforeEach(async () => {
  window.innerWidth = 390
  reset()
  profileId.value = alex.id
  kindAsked.value = true
  server([alex, sam])
  render(<App />)
  await settle()
})
afterEach(() => vi.unstubAllGlobals())

const choose = async (item: string) => {
  fireEvent.click(screen.getByRole('button', { name: 'Profile: Alex' }))
  fireEvent.click(screen.getByRole('menuitem', { name: item }))
  await settle()
}

test('shows the current profile as a circle with its first letter, and its name', () => {
  const button = screen.getByRole('button', { name: 'Profile: Alex' })
  expect(button).toHaveTextContent('AAlex')
  expect(button.querySelector('.fig-profiles-chip')).toHaveStyle({ background: '#1f5fa8' })
})

test('switching sets profileId, and nothing else', async () => {
  const before = deviceSettings.value
  await choose('Switch profile')
  fireEvent.click(screen.getByRole('button', { name: /Sam/ }))
  await settle()
  expect(profileId.value).toBe(sam.id)
  expect(deviceSettings.value).toBe(before)
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Profile: Sam' })).toBeInTheDocument()
})

test('a switch can be cancelled, by button or by Escape, and focus returns', async () => {
  await choose('Switch profile')
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Profile: Alex' })).toHaveFocus()
  await choose('Switch profile')
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(profileId.value).toBe(alex.id)
})

test('opens the settings', async () => {
  await choose('Settings')
  expect(settingsOpen.value).toBe(true)
  expect(screen.getByRole('dialog', { name: 'Settings' })).toBeInTheDocument()
})
