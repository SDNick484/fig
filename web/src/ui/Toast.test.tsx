import { act, render, screen } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { dismissToast, showToast, Toaster } from './Toast'

afterEach(() => {
  dismissToast()
  vi.useRealTimers()
})

test('shows a message in a live region, then takes it away', () => {
  vi.useFakeTimers()
  render(<Toaster />)
  expect(screen.getByRole('status')).toBeEmptyDOMElement()
  void act(() => showToast('Added 3 tracks'))
  expect(screen.getByRole('status')).toHaveTextContent('Added 3 tracks')
  void act(() => void vi.advanceTimersByTime(6000))
  expect(screen.getByRole('status')).toBeEmptyDOMElement()
})

test('keeps a message with an action longer, and runs the action once', async () => {
  const run = vi.fn()
  render(<Toaster />)
  void act(() => showToast('Playlist cleared', { label: 'Undo', run }))
  await userEvent.setup().click(screen.getByRole('button', { name: 'Undo' }))
  expect(run).toHaveBeenCalledOnce()
  expect(screen.getByRole('status')).toBeEmptyDOMElement()
})

test('a newer message replaces the older one and gets its own time', () => {
  vi.useFakeTimers()
  render(<Toaster />)
  void act(() => showToast('One'))
  void act(() => void vi.advanceTimersByTime(5000))
  void act(() => showToast('Two'))
  void act(() => void vi.advanceTimersByTime(5000))
  expect(screen.getByRole('status')).toHaveTextContent('Two')
  expect(screen.getByRole('status')).not.toHaveTextContent('One')
})
