import { act, render, screen, waitFor } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { layoutKind, visiblePane } from '../layout/panes'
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

describe('on the phone', () => {
  /** A bar at the bottom of the screen. Without a height, it is in a pane that is not shown. */
  function bar(top: number, height: number) {
    const element = document.body.appendChild(document.createElement('div'))
    element.dataset.belowToast = ''
    element.getBoundingClientRect = () => new DOMRect(0, top, 390, height)
    return element
  }
  const kind = layoutKind.peek()
  let bars: HTMLElement[]

  beforeEach(() => {
    layoutKind.value = 'phone'
    bars = [bar(700, 90)]
  })
  afterEach(() => {
    bars.forEach((element) => element.remove())
    layoutKind.value = kind
    visiblePane.value = 'context'
  })

  test('a message ends above the highest bar at the bottom', () => {
    bars.push(bar(660, 40))
    render(<Toaster />)
    void act(() => showToast('Added 3 tracks'))
    expect(screen.getByRole('status')).toHaveStyle({ top: '652px', bottom: 'auto' })
  })

  test('it moves when another pane brings a bar of its own', async () => {
    const footer = bar(0, 0)
    bars.push(footer)
    render(<Toaster />)
    void act(() => showToast('Added 3 tracks'))
    expect(screen.getByRole('status')).toHaveStyle({ top: '692px' })
    footer.getBoundingClientRect = () => new DOMRect(0, 660, 390, 40)
    void act(() => void (visiblePane.value = 'playlist'))
    await waitFor(() => expect(screen.getByRole('status')).toHaveStyle({ top: '652px' }))
  })

  test('a new message sees what came into view with it', () => {
    bars.push(bar(660, 40))
    render(<Toaster />)
    void act(() => showToast('Appended an album'))
    bars.push(bar(600, 60))
    void act(() => showToast('Added 3 tracks'))
    expect(screen.getByRole('status')).toHaveStyle({ top: '592px' })
  })

  test('wider screens keep the place from the style sheet', () => {
    layoutKind.value = 'medium'
    render(<Toaster />)
    void act(() => showToast('Added 3 tracks'))
    expect(screen.getByRole('status')).not.toHaveAttribute('style')
  })
})
