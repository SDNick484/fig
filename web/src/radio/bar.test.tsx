// The player bar and the play modes while the radio is in use.
import { act, render, screen, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { layoutKind } from '../layout/panes'
import { createControls } from '../player/controls'
import { settled } from '../player/fakeAudio'
import { inUse } from '../player/inUse'
import { PlayerBar } from '../player/PlayerBar'
import { PlayModes } from '../player/PlayModes'
import type { Setup } from '../player/testPlayer'
import { JAZZ, setupRadio, TEST_FM, type SetupRadio } from './testRadio'

const made = vi.hoisted((): { one?: Setup } => ({}))
vi.mock('../player/store', async () => {
  const { setup } = await import('../player/testPlayer')
  const one = setup()
  made.one = one
  return { player: one.player }
})
const songs = made.one!

let one: SetupRadio
let controls: ReturnType<typeof createControls>
const button = (name: string | RegExp) => screen.getByRole('button', { name })
const none = (name: string | RegExp) => expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
const bar = () => within(screen.getByRole('region', { name: 'Player' }))
const items = () => screen.getAllByRole('menuitem').map((item) => item.textContent)

beforeEach(async () => {
  layoutKind.value = 'wide'
  one = setupRadio()
  controls = createControls(songs.player, one.radio)
  inUse.value = { radio: one.radio, controls }
  songs.player.setSleep(null)
  songs.player.pause()
  songs.player.dispatch({ type: 'clear' })
  await settled()
})
afterEach(() => {
  controls.dispose()
  one.radio.dispose()
  inUse.value = null
  vi.useRealTimers()
})

async function play(title: string | null = null) {
  one.server.now = () => ({ title, problem: null })
  await act(async () => {
    one.radio.play(JAZZ)
    await one.begin()
  })
}

test('shows the station, the name, and Live in place of the seek bar and the time', async () => {
  render(<PlayerBar />)
  await play('A Song by Alex')
  expect(bar().getByText('Example Jazz')).toBeInTheDocument()
  expect(bar().getByText('Live')).toBeInTheDocument()
  expect(button(/A Song by Alex/)).toBeInTheDocument()
  expect(screen.queryByRole('slider', { name: 'Seek' })).not.toBeInTheDocument()
  expect(screen.queryByText('0:00')).not.toBeInTheDocument()
})

test('Pause, Play, Previous, and Next go to the radio, and no song answers', async () => {
  const user = userEvent.setup()
  render(<PlayerBar />)
  await act(() => songs.playing(1, 2))
  const song = vi.spyOn(songs.player, 'next')
  await play()
  await user.click(button('Pause'))
  expect(one.radio.playing.value).toBe(false)
  expect(bar().getByText('Paused')).toBeInTheDocument()
  await user.click(button('Play'))
  expect(one.radio.playing.value).toBe(true)
  await user.click(button('Previous'))
  expect(bar().getByText(TEST_FM.name)).toBeInTheDocument()
  await user.click(button('Next'))
  expect(bar().getByText(JAZZ.name)).toBeInTheDocument()
  expect(song).not.toHaveBeenCalled()
  expect(songs.audio.paused).toBe(true)
  song.mockRestore()
})

test('a song that starts brings the bar back to songs', async () => {
  render(<PlayerBar />)
  await play()
  await act(() => songs.playing(1))
  expect(screen.queryByText('Live')).not.toBeInTheDocument()
  expect(screen.getByRole('slider', { name: 'Seek' })).toBeInTheDocument()
})

test('says that it waits after a moment, tries again, and has failed', async () => {
  vi.useFakeTimers()
  render(<PlayerBar />)
  await act(async () => {
    one.radio.play(JAZZ)
    await settled()
  })
  expect(screen.queryByText('Joining…')).not.toBeInTheDocument()
  await act(async () => {
    await vi.advanceTimersByTimeAsync(250)
  })
  expect(bar().getByText('Joining…')).toBeInTheDocument()

  await act(async () => {
    await one.begin()
    await one.hear(5)
    one.server.now = () => ({ title: null, problem: 'no_answer' })
    await one.cut()
    await one.refuse()
  })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(250)
  })
  expect(bar().getByText('Trying again…')).toBeInTheDocument()
  expect(bar().getByText('The station does not answer.')).toBeInTheDocument()

  one.server.now = () => ({ title: null, problem: 'too_many' })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10_000)
    await one.refuse()
    await settled()
  })
  expect(bar().getByText('Failed')).toBeInTheDocument()
  expect(bar().getByText(/Four other stations are playing/)).toBeInTheDocument()
  expect(button('Retry')).toBeInTheDocument()
})

test('a tap on the name opens the last ones with their times, as text', async () => {
  const user = userEvent.setup()
  render(<PlayerBar />)
  await play('<b>First</b>')
  one.server.now = () => ({ title: 'Second', problem: null })
  await act(async () => {
    one.radio.pause()
    one.radio.resume()
    await one.begin()
  })
  await user.click(button(/Second/))
  const sheet = screen.getByRole('dialog', { name: 'Recent songs' })
  const lines = within(sheet).getAllByRole('listitem')
  expect(lines).toHaveLength(2)
  expect(lines[0]).toHaveTextContent('Second')
  expect(lines[1]).toHaveTextContent('<b>First</b>')
  const at = new Date(one.radio.names.value[0]!.at)
  expect(lines[0]).toHaveTextContent(at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }))
  expect(sheet.querySelector('b')).toBeNull()

  expect(button('Close')).toHaveFocus()
  await user.tab()
  expect(sheet).toContainElement(document.activeElement as HTMLElement)
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(button(/Second/)).toHaveFocus()
})

test('shows only the station when it sends no names', async () => {
  render(<PlayerBar />)
  await play()
  none(/recent songs/i)
})

test('shuffle and repeat are gone, and the sleep timer has no End of this song', async () => {
  const user = userEvent.setup()
  render(<PlayModes />)
  expect(button('Shuffle off')).toBeInTheDocument()
  await play()
  none(/^Shuffle/)
  none(/^Repeat/)
  await user.click(button('Sleep timer'))
  expect(items()).toEqual(['15 minutes', '30 minutes', '45 minutes', '60 minutes'])
})

test('on the phone the sleep timer and Live are in the bar', async () => {
  layoutKind.value = 'phone'
  render(<PlayerBar />)
  await act(() => songs.player.setSleep(30))
  await play('A Song by Alex')
  expect(bar().getByRole('img', { name: 'Stops in 30 min' })).toBeInTheDocument()
  expect(bar().getByText('Live')).toBeInTheDocument()
})
