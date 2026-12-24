import { describe, expect, test, vi } from 'vitest'
import type { Rgb } from './colors'
import { drawMoodbar, moodbarPixels, screenColors } from './draw'

const RED: Rgb = [255, 0, 0]
const BLUE: Rgb = [0, 0, 255]

/** The pixels of one column, top to bottom. */
function column(pixels: Uint8ClampedArray, width: number, x: number): number[][] {
  return Array.from({ length: pixels.length / 4 / width }, (_, y) => [
    ...pixels.subarray((y * width + x) * 4, (y * width + x) * 4 + 4),
  ])
}

describe('columns', () => {
  test('average their samples with integer division', () => {
    expect(screenColors([RED, BLUE, BLUE, BLUE], 2)).toEqual([[127, 0, 127], BLUE])
  })

  test('repeat samples when there are fewer than columns, to the very end', () => {
    // In the C++, column 3 of 6 is black here: it starts and ends on the last sample.
    expect(screenColors([RED, BLUE], 6)).toEqual([RED, RED, RED, BLUE, BLUE, BLUE])
  })
})

describe('the mirrored bar', () => {
  // Height 5: rows 0, 1, and 2 and their mirrors. Row y has coefficients
  // .5, .75, 1 for saturation and .5, .875, 1 for brightness.
  test('is pale at the edges and full in the middle row', () => {
    // Red: saturation 127, 191, 255 (cut), value 255.
    const red = [255, 0, 0, 255]
    const top = [255, 128, 128, 255]
    const next = [255, 64, 64, 255]
    expect(column(moodbarPixels([RED], 1, 5), 1, 0)).toEqual([top, next, red, next, top])
  })

  test('brightens a dark color toward the edges', () => {
    // Gray 100: 255 - 155 * .5 = 177, 255 - 155 * .875 = 119.
    const values = column(moodbarPixels([[100, 100, 100]], 1, 5), 1, 0).map((pixel) => pixel[0])
    expect(values).toEqual([177, 119, 100, 119, 177])
  })

  test('has a full color middle row for an even height, and for one row', () => {
    const even = column(moodbarPixels([RED], 1, 4), 1, 0)
    expect(even).toHaveLength(4)
    expect(even[1]).toEqual([255, 0, 0, 255])
    expect(even[2]).toEqual([255, 0, 0, 255])
    expect(even[0]).toEqual(even[3])
    expect(column(moodbarPixels([RED], 1, 1), 1, 0)).toEqual([[255, 0, 0, 255]])
  })
})

describe('drawMoodbar', () => {
  function canvas(width: number, height: number) {
    const context = {
      createImageData: (w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4) }),
      putImageData: vi.fn<(image: { data: Uint8ClampedArray }, x: number, y: number) => void>(),
      clearRect: vi.fn(),
    }
    const element = { width, height, getContext: () => context } as unknown as HTMLCanvasElement
    return { element, context }
  }

  test('fills the canvas at its own pixel size', () => {
    const { element, context } = canvas(3, 5)
    drawMoodbar(element, [RED])
    expect(context.putImageData).toHaveBeenCalledOnce()
    expect(context.putImageData.mock.calls[0]![0].data).toEqual(moodbarPixels([RED], 3, 5))
  })

  test('clears it when there are no colors', () => {
    const { element, context } = canvas(3, 5)
    drawMoodbar(element, [])
    expect(context.clearRect).toHaveBeenCalledWith(0, 0, 3, 5)
    expect(context.putImageData).not.toHaveBeenCalled()
  })

  test('does nothing without a context', () => {
    const element = { width: 3, height: 5, getContext: () => null } as unknown as HTMLCanvasElement
    expect(() => drawMoodbar(element, [RED])).not.toThrow()
  })
})
