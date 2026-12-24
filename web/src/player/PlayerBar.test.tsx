import { act, fireEvent, render, screen, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { layoutKind } from '../layout/panes'
import { settled } from './fakeAudio'
import { PlayerBar } from './PlayerBar'
import { PlayModes } from './PlayModes'
import { errors, type Setup } from './testPlayer'
import { canSetVolume, volume } from './volume'
import { Toaster } from '../ui/Toast'

const made = vi.hoisted((): { one?: Setup } => ({}))
vi.mock('./store', async () => {
  const { setup } = await import('./testPlayer')
  const one = setup()
  made.one = one
  return { player: one.player }
})
const one = made.one!
const { player } = one

const button = (name: string) => screen.getByRole('button', { name })
const click = (name: string) =>
  act(async () => {
    fireEvent.click(button(name))
    await settled()
  })

beforeEach(async () => {
  layoutKind.value = 'wide'
  one.prepares.clear()
  player.dispatch({ type: 'setShuffle', shuffle: 'off' })
  player.dispatch({ type: 'setRepeat', repeat: 'off' })
  player.pause()
  player.dispatch({ type: 'clear' })
  await settled()
})
afterEach(() => vi.useRealTimers())

test('shows the song and the time, and plays, pauses, and moves on', async () => {
  render(<PlayerBar />)
  expect(screen.getByText('Nothing is playing')).toBeInTheDocument()
  await act(() => one.playing(1, 2))
  expect(screen.getByText('Song 1, Alex')).toBeInTheDocument()
  expect(screen.getByText('0:00 of 3:20')).toBeInTheDocument()
  void act(() => player.seek(65_000))
  expect(screen.getByText('1:05 of 3:20')).toBeInTheDocument()
  expect(screen.getByRole('slider', { name: 'Seek' })).toHaveAttribute('aria-valuenow', '65')

  await click('Pause')
  expect(one.audio.paused).toBe(true)
  await click('Play')
  expect(one.audio.paused).toBe(false)
  await click('Next')
  expect(screen.getByText('Song 2, Alex')).toBeInTheDocument()
  await act(() => one.audio.ready(200))
  await click('Previous')
  expect(screen.getByText('Song 1, Alex')).toBeInTheDocument()
})

test('the slider seeks', async () => {
  render(<PlayerBar />)
  await act(() => one.playing(1))
  fireEvent.keyDown(screen.getByRole('slider', { name: 'Seek' }), { key: 'ArrowRight' })
  expect(one.audio.currentTime).toBe(5)
})

test('says that it is loading only after a moment', async () => {
  render(<PlayerBar />)
  await act(() => one.playing(1, 2))
  vi.useFakeTimers()
  const answer = one.hold(2)
  await click('Next')
  expect(screen.getByText('Song 2, Alex')).toBeInTheDocument()
  expect(screen.queryByText('Loading…')).not.toBeInTheDocument()
  void act(() => void vi.advanceTimersByTime(250))
  expect(screen.getByText('Loading…')).toBeInTheDocument()
  await act(() => answer())
  await act(() => one.audio.ready(200))
  expect(screen.queryByText('Loading…')).not.toBeInTheDocument()
})

test('says what is wrong, and Play becomes Retry', async () => {
  render(<PlayerBar />)
  await act(() => one.list(1))
  one.prepares.set(1, () => errors.login())
  await click('Play')
  expect(screen.getByText('Sign in again, then press Retry.')).toBeInTheDocument()
  one.prepares.clear()
  await click('Retry')
  await act(() => one.audio.ready(200))
  expect(button('Pause')).toBeInTheDocument()
})

test('shuffle and repeat are menus that say what is on', async () => {
  const user = userEvent.setup()
  render(<PlayModes />)
  await user.click(button('Shuffle off'))
  await user.click(screen.getByRole('menuitem', { name: 'Shuffle albums' }))
  expect(player.working.value.shuffle).toBe('albums')
  await user.click(button('Shuffle albums'))
  expect(screen.getByRole('menuitem', { name: 'Shuffle albums ✓' })).toBeInTheDocument()
  await user.keyboard('{Escape}')
  await user.click(button('Repeat off'))
  await user.click(screen.getByRole('menuitem', { name: 'Repeat song' }))
  expect(player.working.value.repeat).toBe('track')
  expect(button('Repeat song')).toHaveClass('fig-player-on')
})

test('while endless, shuffle is off and says why, and repeat is off or song', async () => {
  const user = userEvent.setup()
  render(
    <>
      <PlayModes />
      <Toaster />
    </>,
  )
  await act(() => player.dispatch({ type: 'startDynamic', playlistId: 3, name: 'Any', trackIds: [1, 2] }))
  const shuffle = button('Shuffle is off, because an endless playlist follows the order of its rules.')
  expect(shuffle).toHaveAttribute('aria-disabled', 'true')
  await user.click(shuffle)
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  expect(screen.getByRole('status')).toHaveTextContent(/^Shuffle is off, because/)
  await user.click(button('Repeat off'))
  expect(screen.getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
    'Repeat off ✓', 'Repeat song',
  ])
  await user.click(screen.getByRole('menuitem', { name: 'Repeat song' }))
  expect(player.working.value.repeat).toBe('track')
  await act(() => player.dispatch({ type: 'stopDynamic' }))
  expect(button('Shuffle off')).toHaveAttribute('aria-haspopup', 'menu')
})

test('wide has the modes, the profile, and the volume; the phone has none of them', () => {
  const { rerender } = render(<PlayerBar />)
  const bar = within(screen.getByRole('region', { name: 'Player' }))
  for (const name of ['Shuffle off', 'Repeat off', 'Profile']) {
    expect(bar.getByRole('button', { name })).toBeInTheDocument()
  }
  fireEvent.input(bar.getByRole('slider', { name: 'Volume' }), { target: { value: '40' } })
  expect(volume.value).toBe(0.4)
  layoutKind.value = 'phone'
  rerender(<PlayerBar />)
  expect(bar.getAllByRole('button').map((one) => one.getAttribute('aria-label'))).toEqual([
    'Previous', 'Play', 'Next',
  ])
  expect(bar.queryByRole('slider', { name: 'Volume' })).not.toBeInTheDocument()
})

test('the volume cannot be set where the element ignores it, as on iOS', () => {
  expect(canSetVolume()).toBe(true)
  expect(canSetVolume({ get volume() { return 1 }, set volume(_) {} })).toBe(false)
})
