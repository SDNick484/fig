import { act, render, screen, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { layoutKind } from '../layout/panes'
import { settled } from './fakeAudio'
import { PlayerBar } from './PlayerBar'
import { PlayModes } from './PlayModes'
import type { Setup } from './testPlayer'

const made = vi.hoisted((): { one?: Setup } => ({}))
vi.mock('./store', async () => {
  const { setup } = await import('./testPlayer')
  const one = setup()
  made.one = one
  return { player: one.player }
})
const one = made.one!
const { player } = one

const items = () => screen.getAllByRole('menuitem').map((item) => item.textContent)
const button = (name: string) => screen.getByRole('button', { name })

beforeEach(async () => {
  layoutKind.value = 'wide'
  player.setSleep(null)
  player.pause()
  player.dispatch({ type: 'clear' })
  await settled()
})
afterEach(() => vi.useRealTimers())

test('the menu sets it and turns it off, and the button and the bar say so', async () => {
  const user = userEvent.setup()
  render(<PlayerBar />)
  await act(() => one.playing(1, 2))
  await user.click(button('Sleep timer'))
  expect(items()).toEqual(['15 minutes', '30 minutes', '45 minutes', '60 minutes', 'End of this song'])
  await user.click(screen.getByRole('menuitem', { name: '30 minutes' }))
  expect(player.sleep.value).toBe(30)
  expect(button('Sleep timer: stops in 30 min')).toHaveClass('fig-player-on')
  expect(screen.getByRole('img', { name: 'Stops in 30 min' })).toHaveTextContent('30 min')

  await user.click(button('Sleep timer: stops in 30 min'))
  await user.click(screen.getByRole('menuitem', { name: 'End of this song' }))
  expect(screen.getByRole('img', { name: 'Stops after this song' })).toHaveTextContent('Last song')
  await user.click(button('Sleep timer: stops after this song'))
  expect(items()).toEqual([
    '15 minutes', '30 minutes', '45 minutes', '60 minutes', 'End of this song ✓', 'Turn off',
  ])
  await user.click(screen.getByRole('menuitem', { name: 'Turn off' }))
  expect(player.sleep.value).toBeNull()
  expect(button('Sleep timer')).not.toHaveClass('fig-player-on')
  expect(screen.queryByRole('img', { name: /^Stops/ })).not.toBeInTheDocument()
})

test('the minutes count down', async () => {
  vi.useFakeTimers()
  render(<PlayerBar />)
  await act(() => one.playing(1, 2))
  await act(() => player.setSleep(15))
  await act(async () => void (await vi.advanceTimersByTimeAsync(61_000)))
  expect(screen.getByRole('img', { name: 'Stops in 14 min' })).toBeInTheDocument()
  expect(button('Sleep timer: stops in 14 min')).toBeInTheDocument()
})

test('without a song there is no end of this song', async () => {
  const user = userEvent.setup()
  render(<PlayModes />)
  await user.click(button('Sleep timer'))
  expect(screen.getByRole('menuitem', { name: 'End of this song' })).toBeDisabled()
  expect(screen.getByRole('menuitem', { name: '15 minutes' })).toBeEnabled()
})

test('on the phone the bar says it beside the position', async () => {
  layoutKind.value = 'phone'
  render(<PlayerBar />)
  await act(() => one.playing(1, 2))
  await act(() => player.setSleep(45))
  const bar = within(screen.getByRole('region', { name: 'Player' }))
  expect(bar.getByText('0:00 of 3:20').nextSibling).toHaveAccessibleName('Stops in 45 min')
})
