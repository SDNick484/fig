import { act, fireEvent, render, screen } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { resize } from '../testResizeObserver'
import { VirtualList } from './VirtualList'

const items = Array.from({ length: 10_000 }, (_, index) => `Song ${index + 1}`)

function show(onActivate = vi.fn(), list: readonly string[] = items) {
  const element = (now: readonly string[]) => (
    <VirtualList
      label="Songs"
      items={now}
      rowHeight={40}
      rowKey={(item) => item}
      renderRow={(item) => <span>{item}</span>}
      onActivate={onActivate}
    />
  )
  const view = render(element(list))
  return {
    onActivate,
    list: screen.getByRole('list', { name: 'Songs' }),
    change: (next: readonly string[]) => view.rerender(element(next)),
  }
}

const rows = () => screen.getAllByRole('listitem')
const scroll = (list: HTMLElement, top: number) => {
  list.scrollTop = top
  fireEvent.scroll(list)
}

test('renders only the rows near the screen', () => {
  const { list } = show()
  expect(rows().length).toBeLessThan(40)
  expect(screen.getByText('Song 1')).toBeInTheDocument()
  scroll(list, 40 * 5000)
  expect(screen.getByText('Song 5001')).toBeInTheDocument()
  expect(screen.queryByText('Song 100')).not.toBeInTheDocument()
  expect(rows().length).toBeLessThan(40)
  expect(screen.getByText('Song 5001').closest('[role=listitem]')).toHaveStyle({ top: '200000px' })
})

test('takes its size from the screen', () => {
  const { list } = show()
  void act(() => resize(list, 300, 2000))
  expect(rows().length).toBeGreaterThan(50)
})

test('tells assistive technology where a row is in the whole list', () => {
  show()
  expect(rows()[0]).toHaveAttribute('aria-posinset', '1')
  expect(rows()[0]).toHaveAttribute('aria-setsize', '10000')
})

test('keeps focus on the row while the keyboard moves through the list', async () => {
  const user = userEvent.setup()
  const { list, onActivate } = show()
  await user.tab()
  expect(document.activeElement).toHaveTextContent(/^Song 1$/)
  for (let step = 0; step < 30; step++) await user.keyboard('{ArrowDown}')
  expect(document.activeElement).toHaveTextContent(/^Song 31$/)
  expect(list.scrollTop).toBeGreaterThan(0)
  await user.keyboard('{End}')
  expect(document.activeElement).toHaveTextContent(/^Song 10000$/)
  await user.keyboard('{Home}')
  expect(document.activeElement).toHaveTextContent(/^Song 1$/)
  expect(list.scrollTop).toBe(0)
  await user.keyboard('{PageDown}{Enter}')
  expect(onActivate).toHaveBeenCalledWith('Song 16', 15)
})

test('keeps the focused row when it is scrolled far away', async () => {
  const user = userEvent.setup()
  const { list } = show()
  await user.tab()
  const focused = document.activeElement
  scroll(list, 40 * 5000)
  expect(document.activeElement).toBe(focused)
  await user.keyboard('{ArrowDown}')
  expect(document.activeElement).toHaveTextContent(/^Song 2$/)
  expect(list.scrollTop).toBeLessThanOrEqual(40)
})

test('has one row in the tab order, and it follows the focused item', async () => {
  const user = userEvent.setup()
  const { change } = show(vi.fn(), items.slice(0, 5))
  await user.tab()
  await user.keyboard('{ArrowDown}')
  change(['New', ...items.slice(0, 5)])
  const inOrder = rows().filter((row) => row.tabIndex === 0)
  expect(inOrder).toHaveLength(1)
  expect(inOrder[0]).toHaveTextContent(/^Song 2$/)
})

test('keeps its place while hidden', () => {
  const { list } = show()
  scroll(list, 4000)
  void act(() => resize(list, 0, 0))
  list.scrollTop = 0 // browsers may forget it for an element that is not shown
  void act(() => resize(list, 300, 600))
  expect(list.scrollTop).toBe(4000)
})

test('leaves keys alone that a field in a row needs', async () => {
  const user = userEvent.setup()
  render(
    <VirtualList
      label="Songs"
      items={['a', 'b']}
      rowHeight={40}
      rowKey={(item) => item}
      renderRow={(item) => <input aria-label={item} />}
    />,
  )
  await user.click(screen.getByLabelText('a'))
  await user.keyboard('{ArrowDown}')
  expect(document.activeElement).toBe(screen.getByLabelText('a'))
})

test('passes over the rows it is told to skip', async () => {
  const user = userEvent.setup()
  render(
    <VirtualList
      label="Songs"
      items={['# A', 'a1', '# B', 'b1']}
      rowHeight={40}
      rowKey={(item) => item}
      skip={(item) => item.startsWith('#')}
      renderRow={(item) => <span>{item}</span>}
    />,
  )
  await user.tab()
  expect(document.activeElement).toHaveTextContent('a1')
  await user.keyboard('{ArrowDown}')
  expect(document.activeElement).toHaveTextContent('b1')
  await user.keyboard('{ArrowUp}{ArrowUp}')
  expect(document.activeElement).toHaveTextContent('a1')
  await user.keyboard('{End}{Home}')
  expect(document.activeElement).toHaveTextContent('a1')
  expect(rows()[0]).not.toHaveAttribute('tabindex')
})

test('starts where it is told and reports scrolling', () => {
  const onScroll = vi.fn()
  render(
    <VirtualList
      label="Songs"
      items={items}
      rowHeight={40}
      rowKey={(item) => item}
      renderRow={(item) => <span>{item}</span>}
      initialScrollTop={4000}
      onScroll={onScroll}
    />,
  )
  const list = screen.getByRole('list', { name: 'Songs' })
  expect(list.scrollTop).toBe(4000)
  expect(screen.getByText('Song 101')).toBeInTheDocument()
  scroll(list, 8000)
  expect(onScroll).toHaveBeenLastCalledWith(8000)
})
