import { fireEvent, render, screen } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { Stars } from './Stars'

test('says the rating in words', () => {
  const view = render(<Stars value={7} />)
  expect(screen.getByRole('img', { name: '3.5 of 5 stars' })).toBeInTheDocument()
  view.rerender(<Stars value={null} />)
  expect(screen.getByRole('img', { name: 'Not rated' })).toBeInTheDocument()
})

test('changes by half stars with the keyboard', async () => {
  const user = userEvent.setup()
  const change = vi.fn()
  render(<Stars value={4} onChange={change} />)
  const slider = screen.getByRole('slider', { name: 'Rating' })
  expect(slider).toHaveAttribute('aria-valuenow', '4')
  expect(slider).toHaveAttribute('aria-valuetext', '2 of 5 stars')
  await user.tab()
  await user.keyboard('{ArrowRight}{ArrowLeft}{Home}{End}{Delete}')
  expect(change.mock.calls.map(([value]) => value as unknown)).toEqual([5, 3, 0, 10, null])
})

test('a tap gives the half star under it, and tapping it again clears', () => {
  const change = vi.fn()
  render(<Stars value={5} onChange={change} />)
  const slider = screen.getByRole('slider')
  vi.spyOn(slider, 'getBoundingClientRect').mockReturnValue({ left: 100, width: 200 } as DOMRect)
  fireEvent.click(slider, { clientX: 281, detail: 1 })
  fireEvent.click(slider, { clientX: 195, detail: 1 })
  expect(change.mock.calls.map(([value]) => value as unknown)).toEqual([10, null])
})

function inline(value: number | null, width: number) {
  const change = vi.fn()
  const outside = vi.fn()
  render(
    <div onClick={outside} onKeyDown={outside}>
      <Stars value={value} onChange={change} inline />
    </div>,
  )
  const slider = screen.getByRole('slider')
  vi.spyOn(slider, 'getBoundingClientRect').mockReturnValue({ left: 0, width } as DOMRect)
  return { change, outside, slider }
}

test('small stars give whole ones to a finger, and halves to a mouse', () => {
  const { change, outside, slider } = inline(8, 80)
  for (const pointerType of ['touch', 'mouse']) {
    for (const clientX of [36, 52]) {
      fireEvent.pointerDown(slider, { pointerType })
      fireEvent.click(slider, { clientX, detail: 1 })
    }
  }
  expect(change.mock.calls).toEqual([[6, 'tap'], [null, 'tap'], [5, 'tap'], [7, 'tap']])
  expect(outside).not.toHaveBeenCalled()
})

test('large stars give halves to a finger too', () => {
  const { change, slider } = inline(null, 160)
  fireEvent.pointerDown(slider, { pointerType: 'touch' })
  fireEvent.click(slider, { clientX: 72, detail: 1 })
  expect(change.mock.calls).toEqual([[5, 'tap']])
})

test('in a list, a double-click rates once, and what belongs to the list goes on to it', async () => {
  const user = userEvent.setup()
  const { change, outside, slider } = inline(null, 80)
  fireEvent.click(slider, { clientX: 79, detail: 1 })
  fireEvent.click(slider, { clientX: 79, detail: 2 })
  expect(change.mock.calls).toEqual([[10, 'tap']])
  expect(outside).not.toHaveBeenCalled()
  fireEvent.click(slider, { clientX: 79, detail: 1, ctrlKey: true })
  expect(outside).toHaveBeenCalledTimes(1)
  slider.focus()
  await user.keyboard('{ArrowDown}')
  expect(outside).toHaveBeenCalledTimes(2)
  expect(change).toHaveBeenCalledTimes(1)
  await user.keyboard('{ArrowRight}')
  expect(change).toHaveBeenLastCalledWith(1, 'key')
})
