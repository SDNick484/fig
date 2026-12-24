import { screen, waitFor } from '@testing-library/preact'
import { expect, test } from 'vitest'

test('renders the app into the page', async () => {
  const root = document.body.appendChild(document.createElement('div'))
  root.id = 'app'
  await import('./main')
  await waitFor(() => expect(screen.getByRole('heading', { name: 'fig' })).toBeInTheDocument())
})

test('tells theme.js the choice when it changes', async () => {
  await import('./main')
  const { deviceSettings } = await import('./player/commands')
  const told: unknown[] = []
  const hear = (event: Event) => told.push((event as CustomEvent).detail)
  window.addEventListener('fig-theme', hear)
  deviceSettings.value = { ...deviceSettings.value, theme: 'dark' }
  deviceSettings.value = { ...deviceSettings.value, lastPlayedAt: 1 }
  deviceSettings.value = { ...deviceSettings.value, theme: 'auto' }
  window.removeEventListener('fig-theme', hear)
  expect(told).toEqual(['dark', 'auto'])
})

test('has browser storage, which later features keep state in', () => {
  localStorage.setItem('key', 'value')
  expect(localStorage.getItem('key')).toBe('value')
})
