import { fireEvent, render, screen } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { Menu } from './Menu'

function show() {
  const chosen = vi.fn()
  const rowClicked = vi.fn()
  render(
    <div onClick={rowClicked} onKeyDown={rowClicked}>
      <Menu
        label="Actions for Song"
        items={[
          { label: 'Queue', onSelect: () => void chosen('queue') },
          { label: 'Rate', onSelect: () => void chosen('rate'), disabled: true },
          { label: 'Remove', onSelect: () => void chosen('remove') },
        ]}
      />
    </div>,
  )
  return { chosen, rowClicked, button: screen.getByRole('button', { name: 'Actions for Song' }) }
}

test('opens from its button, with focus on the first item', async () => {
  const user = userEvent.setup()
  const { button, rowClicked } = show()
  expect(button).toHaveAttribute('aria-haspopup', 'menu')
  expect(button).toHaveAttribute('aria-expanded', 'false')
  await user.click(button)
  expect(button).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByRole('menu', { name: 'Actions for Song' })).toBeInTheDocument()
  expect(screen.getByRole('menuitem', { name: 'Queue' })).toHaveFocus()
  expect(rowClicked).not.toHaveBeenCalled()
})

test('moves with the arrow keys, skipping what is disabled', async () => {
  const user = userEvent.setup()
  const { button } = show()
  await user.click(button)
  await user.keyboard('{ArrowDown}')
  expect(screen.getByRole('menuitem', { name: 'Remove' })).toHaveFocus()
  await user.keyboard('{ArrowDown}')
  expect(screen.getByRole('menuitem', { name: 'Queue' })).toHaveFocus()
  await user.keyboard('{End}')
  expect(screen.getByRole('menuitem', { name: 'Remove' })).toHaveFocus()
  await user.keyboard('{Home}{ArrowUp}')
  expect(screen.getByRole('menuitem', { name: 'Remove' })).toHaveFocus()
})

test('closes on Escape and returns focus', async () => {
  const user = userEvent.setup()
  const { button, rowClicked } = show()
  await user.click(button)
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  expect(button).toHaveFocus()
  expect(rowClicked).not.toHaveBeenCalled()
})

test('closes on a tap outside and returns focus, without tapping what is under it', async () => {
  const user = userEvent.setup()
  const { button, rowClicked, chosen } = show()
  await user.click(button)
  await user.click(screen.getByTestId('menu-backdrop'))
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  expect(button).toHaveFocus()
  expect(rowClicked).not.toHaveBeenCalled()
  expect(chosen).not.toHaveBeenCalled()
})

test('runs the chosen item and closes', async () => {
  const user = userEvent.setup()
  const { button, chosen } = show()
  await user.click(button)
  await user.click(screen.getByRole('menuitem', { name: 'Remove' }))
  expect(chosen).toHaveBeenCalledExactlyOnceWith('remove')
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  expect(button).toHaveFocus()
})

test('stars in the menu rate, and a tap on them closes it', async () => {
  const user = userEvent.setup()
  const rate = vi.fn()
  render(
    <Menu
      label="Actions for Song"
      items={[
        { label: 'Queue', onSelect: () => {} },
        { label: 'Rate', rating: 6, onRate: rate },
        { label: 'Remove', onSelect: () => {} },
      ]}
    />,
  )
  const button = screen.getByRole('button', { name: 'Actions for Song' })
  await user.click(button)
  await user.keyboard('{ArrowDown}')
  const slider = screen.getByRole('slider', { name: 'Rate' })
  expect(slider).toHaveFocus()
  expect(slider).toHaveAttribute('aria-valuetext', '3 of 5 stars')
  await user.keyboard('{ArrowRight}')
  expect(rate).toHaveBeenLastCalledWith(7)
  await user.keyboard('{ArrowDown}')
  expect(screen.getByRole('menuitem', { name: 'Remove' })).toHaveFocus()
  await user.keyboard('{ArrowUp}{Enter}')
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()

  await user.click(button)
  const stars = screen.getByRole('slider', { name: 'Rate' })
  vi.spyOn(stars, 'getBoundingClientRect').mockReturnValue({ left: 0, width: 160 } as DOMRect)
  fireEvent.click(stars, { clientX: 159, detail: 1 })
  expect(rate).toHaveBeenLastCalledWith(10)
  await vi.waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument())
  expect(button).toHaveFocus()
})

test('a menu that would leave the screen on the left starts at its edge', async () => {
  const rect = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect')
  for (const [left, expected] of [[-168, { left: '4px', right: 'auto' }], [20, { left: '', right: '900px' }]] as const) {
    rect.mockReturnValue({ left, right: window.innerWidth - 900, top: 0, bottom: 40 } as DOMRect)
    const { unmount } = render(<Menu label="Shuffle" items={[{ label: 'Songs', onSelect: () => {} }]} />)
    await userEvent.click(screen.getByRole('button', { name: 'Shuffle' }))
    const { style } = screen.getByRole('menu')
    expect({ left: style.left, right: style.right }).toEqual(expected)
    unmount()
  }
  rect.mockRestore()
})
