import { fireEvent, render, screen } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { AddActions } from './AddActions'

test('the plus button appends, and the menu offers the five actions', async () => {
  const onAction = vi.fn()
  const outer = vi.fn()
  render(
    <div onDblClick={outer}>
      <AddActions name="Harbor" menuLabel="More for Harbor" onAction={onAction} />
    </div>,
  )
  const user = userEvent.setup()
  const plus = screen.getByRole('button', { name: 'Append Harbor' })
  await user.click(plus)
  expect(onAction).toHaveBeenLastCalledWith('append')
  fireEvent.dblClick(plus)
  expect(outer).not.toHaveBeenCalled()
  for (const [label, action] of [
    ['Append', 'append'],
    ['Play next', 'playNext'],
    ['Queue', 'queue'],
    ['Play now', 'playNow'],
    ['Replace playlist', 'replace'],
  ] as const) {
    await user.click(screen.getByRole('button', { name: 'More for Harbor' }))
    await user.click(screen.getByRole('menuitem', { name: label }))
    expect(onAction).toHaveBeenLastCalledWith(action)
  }
})
