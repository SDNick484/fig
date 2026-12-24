import { act, fireEvent, render, screen } from '@testing-library/preact'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { resize } from '../testResizeObserver'
import { resetMoodbars, warmMoodbar } from './fetch'
import { SeekBar } from './SeekBar'
import { failed, fetchMock, paths, pending, ready, recordCanvases } from './testMoodbar'

let drawn: ReturnType<typeof recordCanvases>

beforeEach(() => {
  resetMoodbars()
  void vi.useFakeTimers()
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('devicePixelRatio', 1)
  fetchMock.mockImplementation(() => Promise.resolve(ready()))
  drawn = recordCanvases()
})

afterEach(() => {
  fetchMock.mockReset()
  void vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

/** Let answers arrive and frames be painted. */
// act() runs effects when it ends, so a second one lets the frame they ask for happen.
async function settle(ms = 100) {
  for (const wait of [ms, 20]) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(wait)
    })
  }
}

const onSeek = vi.fn<(ms: number) => void>()
beforeEach(() => onSeek.mockReset())

type Props = Partial<Parameters<typeof SeekBar>[0]>

function bar(props: Props = {}) {
  return (
    <SeekBar trackId={1} lengthMs={200_000} positionMs={50_000} style="normal" onSeek={onSeek} {...props} />
  )
}

async function shown(props: Props = {}) {
  const view = render(bar(props))
  await settle()
  const slider = screen.getByRole('slider', { name: 'Seek' })
  // 400 px wide, starting 100 px from the left.
  slider.getBoundingClientRect = () => ({ left: 100, width: 400 }) as DOMRect
  return { ...view, slider, update: (next: Props) => view.rerender(bar({ ...props, ...next })) }
}

const handle = (slider: HTMLElement) => slider.querySelector<HTMLElement>('.fig-moodbar-head')!
const played = (slider: HTMLElement) => slider.querySelector<HTMLElement>('.fig-moodbar-played')!

function pointer(slider: HTMLElement, type: string, x = 0, more: object = {}) {
  // jsdom has no PointerEvent, so the fields are put on a plain event.
  const event = new Event(type, { bubbles: true, cancelable: true })
  Object.assign(event, { clientX: x, pointerId: 1, button: 0, ...more })
  void act(() => void slider.dispatchEvent(event))
}

describe('the moodbar', () => {
  test('is a plain bar until the data arrives, then is drawn', async () => {
    let answer: (response: Response) => void = () => {}
    fetchMock.mockImplementation(() => new Promise((resolve) => (answer = resolve)))
    await shown()
    expect(drawn).toHaveLength(0)
    answer(ready())
    await settle()
    expect(drawn).toHaveLength(1)
  })

  test('polls on 202 with the time the server gave, then stops', async () => {
    fetchMock.mockResolvedValueOnce(pending('3'))
    await shown()
    expect(paths()).toEqual(['/api/moodbar/1'])
    await settle(2800)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await settle(200)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(drawn).toHaveLength(1)
    await settle(60_000)
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  test('polls for the current track only', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(pending()))
    const { update, unmount } = await shown()
    update({ trackId: 2 })
    await settle(3100)
    expect(paths()).toEqual(['/api/moodbar/1', '/api/moodbar/2', '/api/moodbar/2'])
    unmount()
    await settle(60_000)
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })

  test('does not draw a late answer for an earlier track', async () => {
    const answers: ((response: Response) => void)[] = []
    fetchMock.mockImplementation(() => new Promise((resolve) => answers.push(resolve)))
    const { update } = await shown()
    update({ trackId: 2 })
    await settle()
    answers[0]!(ready())
    await settle()
    expect(drawn).toHaveLength(0)
  })

  test('gives up on 404, and tries again after a fault', async () => {
    fetchMock.mockResolvedValueOnce(failed(404, 'not_found'))
    const { update } = await shown()
    await settle(60_000)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    fetchMock.mockRejectedValueOnce(new Error('down'))
    update({ trackId: 2 })
    await settle(11_000)
    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(drawn).toHaveLength(1)
  })

  test('uses a warmed track at once, and fetches again for another style', async () => {
    await warmMoodbar(1, 'normal')
    fetchMock.mockClear()
    const { update } = await shown()
    expect(fetchMock).not.toHaveBeenCalled()
    expect(drawn).toHaveLength(1)
    update({ style: 'angry' })
    await settle()
    expect(paths()).toEqual(['/api/moodbar/1'])
    expect(drawn).toHaveLength(2)
  })

  test('is sharp on a dense screen, and follows its size and the density', async () => {
    let changed = () => {}
    vi.stubGlobal('devicePixelRatio', 2)
    vi.stubGlobal('matchMedia', () => ({
      addEventListener: (_: string, listener: () => void) => (changed = listener),
      removeEventListener: () => {},
    }))
    const { container } = await shown()
    const canvas = container.querySelector('canvas')!
    void act(() => resize(canvas, 300, 30))
    await settle()
    expect([canvas.width, canvas.height]).toEqual([600, 60])
    expect(drawn.at(-1)).toMatchObject({ width: 600, height: 60 })
    vi.stubGlobal('devicePixelRatio', 3)
    void act(() => changed())
    await settle()
    expect([canvas.width, canvas.height]).toEqual([900, 90])
  })

  test('is not repainted when only the position moves', async () => {
    const { slider, update } = await shown()
    const painted = drawn.length
    const frames = vi.spyOn(window, 'requestAnimationFrame')
    for (const positionMs of [50_250, 50_500, 50_750, 100_000]) {
      update({ positionMs })
      await settle(250)
    }
    expect(drawn).toHaveLength(painted)
    expect(frames).not.toHaveBeenCalled()
    expect(handle(slider).style.left).toBe('50%')
    expect(played(slider).style.width).toBe('50%')
  })
})

describe('seeking', () => {
  test('a click seeks', async () => {
    const { slider } = await shown()
    pointer(slider, 'pointerdown', 200)
    expect(onSeek).not.toHaveBeenCalled()
    pointer(slider, 'pointerup', 200)
    expect(onSeek).toHaveBeenCalledExactlyOnceWith(50_000)
  })

  test('a drag shows the target, holds the handle, and seeks on release', async () => {
    const { slider, update } = await shown()
    const capture = vi.fn()
    slider.setPointerCapture = capture
    pointer(slider, 'pointerdown', 200)
    expect(capture).toHaveBeenCalledWith(1)
    pointer(slider, 'pointermove', 400)
    update({ positionMs: 51_000 })
    expect(handle(slider).style.left).toBe('75%')
    expect(slider).toHaveTextContent('2:30')
    expect(slider).toHaveAttribute('aria-valuetext', '2 minutes 30 seconds of 3 minutes 20 seconds')
    expect(onSeek).not.toHaveBeenCalled()
    pointer(slider, 'pointerup', 900) // past the end
    expect(onSeek).toHaveBeenCalledExactlyOnceWith(200_000)
    expect(slider).not.toHaveTextContent(':')
  })

  test.each(['pointercancel', 'lostpointercapture', 'Escape'])('%s gives up', async (how) => {
    const { slider } = await shown()
    pointer(slider, 'pointerdown', 400)
    if (how === 'Escape') fireEvent.keyDown(window, { key: 'Escape' })
    else pointer(slider, how)
    expect(handle(slider).style.left).toBe('25%')
    pointer(slider, 'pointerup', 400)
    expect(onSeek).not.toHaveBeenCalled()
  })

  test('other fingers and buttons are ignored', async () => {
    const { slider } = await shown()
    pointer(slider, 'pointerdown', 200, { button: 2 })
    pointer(slider, 'pointerup', 200)
    expect(onSeek).not.toHaveBeenCalled()
    pointer(slider, 'pointerdown', 200)
    pointer(slider, 'pointerdown', 400, { pointerId: 2 })
    pointer(slider, 'pointerup', 400, { pointerId: 2 })
    expect(onSeek).not.toHaveBeenCalled()
    pointer(slider, 'pointerup', 200)
    expect(onSeek).toHaveBeenCalledExactlyOnceWith(50_000)
  })

  test('a drag ends without a seek when the track changes', async () => {
    const { slider, update } = await shown()
    pointer(slider, 'pointerdown', 400)
    update({ trackId: 2 })
    await settle()
    pointer(slider, 'pointerup', 400)
    expect(onSeek).not.toHaveBeenCalled()
  })

  test('arrow keys move 5 seconds, within the track', async () => {
    const { slider, update } = await shown()
    fireEvent.keyDown(slider, { key: 'ArrowRight' })
    expect(onSeek).toHaveBeenLastCalledWith(55_000)
    fireEvent.keyDown(slider, { key: 'ArrowLeft' })
    expect(onSeek).toHaveBeenLastCalledWith(45_000)
    update({ positionMs: 2000 })
    fireEvent.keyDown(slider, { key: 'ArrowLeft' })
    expect(onSeek).toHaveBeenLastCalledWith(0)
    fireEvent.keyDown(slider, { key: 'End' })
    expect(onSeek).toHaveBeenLastCalledWith(200_000)
    fireEvent.keyDown(slider, { key: 'Home' })
    expect(onSeek).toHaveBeenLastCalledWith(0)
  })

  test('is a slider with a spoken time', async () => {
    const { slider, update } = await shown()
    expect(slider).toHaveAttribute('tabindex', '0')
    expect(slider).toHaveAttribute('aria-valuemin', '0')
    expect(slider).toHaveAttribute('aria-valuemax', '200')
    expect(slider).toHaveAttribute('aria-valuenow', '50')
    expect(slider).toHaveAttribute('aria-valuetext', '50 seconds of 3 minutes 20 seconds')
    update({ lengthMs: 3_661_000, positionMs: 61_000 })
    expect(slider).toHaveAttribute('aria-valuetext', '1 minute 1 second of 1 hour 1 minute 1 second')
  })

  test.each([{ lengthMs: 0 }, { lengthMs: null }, { trackId: null }])('%o disables it', async (props) => {
    const { slider } = await shown(props)
    expect(slider).toHaveAttribute('aria-disabled', 'true')
    expect(slider).toHaveAttribute('tabindex', '-1')
    pointer(slider, 'pointerdown', 200)
    pointer(slider, 'pointerup', 200)
    fireEvent.keyDown(slider, { key: 'ArrowRight' })
    expect(onSeek).not.toHaveBeenCalled()
    expect(handle(slider)).toBeNull()
  })

})
