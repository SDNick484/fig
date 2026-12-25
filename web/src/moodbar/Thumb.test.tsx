import { act, render } from '@testing-library/preact'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { resetMoodbars } from './fetch'
import { fetchMock, paths, pending, ready, recordCanvases } from './testMoodbar'
import { MoodbarThumb } from './Thumb'

let drawn: ReturnType<typeof recordCanvases>
let show: (onScreen: boolean) => void

beforeEach(() => {
  resetMoodbars()
  void vi.useFakeTimers()
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('devicePixelRatio', 2)
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
        show = (isIntersecting) => void act(() => callback([{ isIntersecting }]))
      }
      observe() {}
      disconnect() {}
    },
  )
  drawn = recordCanvases()
})

afterEach(() => {
  fetchMock.mockReset()
  void vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

// act() runs effects when it ends, so a second one lets the frame they ask for happen.
async function settle(ms = 100) {
  for (const wait of [ms, 20]) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(wait)
    })
  }
}

describe('a row thumbnail', () => {
  test('asks only when on screen, at the lower priority, and draws', async () => {
    fetchMock.mockResolvedValue(ready())
    const { container } = render(<MoodbarThumb trackId={5} style="normal" />)
    await settle()
    expect(fetchMock).not.toHaveBeenCalled()
    show(true)
    await settle()
    expect(paths()).toEqual(['/api/moodbar/5?next=1'])
    const canvas = container.querySelector('canvas')!
    expect(canvas).toHaveClass('fig-moodbar-thumb')
    expect(drawn.at(-1)).toMatchObject({ canvas })
    expect(container.querySelector('[role="slider"]')).toBeNull()
  })

  test('shows nothing for 202, and draws once the moodbar is built', async () => {
    fetchMock.mockResolvedValueOnce(pending()).mockResolvedValueOnce(ready())
    render(<MoodbarThumb trackId={5} style="normal" />)
    show(true)
    await settle()
    expect(drawn).toHaveLength(0)
    await settle(3000)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(drawn).toHaveLength(1)
  })

  test('stops asking while off screen, and asks at once when back', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(pending()))
    render(<MoodbarThumb trackId={5} style="normal" />)
    show(true)
    await settle()
    show(false)
    await settle(60_000)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    show(true)
    await settle()
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  test('stops asking once it is removed, as by scrolling the list', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(pending()))
    const { unmount } = render(<MoodbarThumb trackId={5} style="normal" />)
    show(true)
    await settle()
    unmount()
    await settle(60_000)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  test('is not painted by a late answer for the song it showed before', async () => {
    let answer: (response: Response) => void = () => {}
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)))
    fetchMock.mockImplementation(() => Promise.resolve(pending()))
    const { rerender } = render(<MoodbarThumb trackId={5} style="normal" />)
    show(true)
    await settle()
    rerender(<MoodbarThumb trackId={6} style="normal" />)
    show(true)
    await settle()
    answer(ready())
    await settle()
    expect(drawn).toHaveLength(0)
  })

  test('does not keep the colors of the track it showed before', async () => {
    fetchMock.mockResolvedValueOnce(ready()).mockResolvedValue(pending())
    const { rerender, container } = render(<MoodbarThumb trackId={5} style="normal" />)
    show(true)
    await settle()
    const canvas = container.querySelector('canvas')!
    const clear = vi.fn()
    vi.spyOn(canvas, 'getContext').mockReturnValue({ clearRect: clear } as never)
    rerender(<MoodbarThumb trackId={6} style="normal" />)
    show(true)
    await settle()
    expect(clear).toHaveBeenCalled()
  })
})
