import { screen, waitFor } from '@testing-library/preact'
import { expect, test } from 'vitest'

test('renders the app into the page', async () => {
  const root = document.body.appendChild(document.createElement('div'))
  root.id = 'app'
  await import('./main')
  await waitFor(() => expect(screen.getByRole('heading', { name: 'fig' })).toBeInTheDocument())
})

test('has browser storage, which later features keep state in', () => {
  localStorage.setItem('key', 'value')
  expect(localStorage.getItem('key')).toBe('value')
})
